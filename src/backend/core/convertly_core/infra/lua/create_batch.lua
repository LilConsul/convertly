-- Create a batch and its items at once, then release as many held items as the owner has free
-- active slots: 1 created, 0 when a source file is gone, expired or another session's, 2 when
-- the caller expects the stored batch to have a status (the last ARGV) and it has another (then
-- nothing is written). The unpacking worker expects `unpacking`: the batch hash it passes then
-- overwrites the status and the other fields it carries (`in_progress`, the skipped pairs, ...).
-- Every new item is a `not_started` conversion with stage `held` and `batch` set: its source is
-- pinned, it joins the owner's index and gets a `progress` / `held` event. Reused items (an
-- earlier succeeded conversion) only take their place in `batch:{id}:items`.
-- KEYS: batch:{id}, batch:{id}:items, batch:{id}:held, batches:open, batches:owner:{owner},
--       convs:owner:{owner}, convs:active:{owner}, session:{owner}:events,
--       then file:{id} and file:{id}:pins per source (S of them),
--       then conv:{id} and conv:{id}:events per new item (N),
--       then conv:{member} per listed active member (M),
--       then conv:{id}, conv:{id}:events, pending:{queue}:{owner}, pending:{queue}:sessions per
--       release candidate (R: the first new items, at most the limit)
-- ARGV: owner, now, session TTL (ms), the active-conversions limit, the batch as a JSON
--       object {id, hash = {...}}, the items' expires_at, S, N, M, R, the batch's ordered item ids as a JSON array,
--       then the S source ids, the N items (each a JSON object {id, hash = {...}, source = <index of
--       its source, 1-based>}), the M member ids, the R candidate ids, the status the stored
--       batch must have ('' for any, also a batch not stored yet)
-- Runs after join_rotation_fn.lua, emit_fn.lua and release_held_fn.lua (core).
local owner, now, ttl, limit = ARGV[1], tonumber(ARGV[2]), ARGV[3], ARGV[4]
local expires_at = ARGV[6]
local s, n, m, r = tonumber(ARGV[7]), tonumber(ARGV[8]), tonumber(ARGV[9]), tonumber(ARGV[10])
local a = 11 -- ARGV index of the ordered ids; the lists follow it
local fk = 8 -- KEYS before the sources

local expect = ARGV[a + s + n + m + r + 1]
if expect ~= '' and redis.call('HGET', KEYS[1], 'status') ~= expect then return 2 end

for i = 1, s do
  local f = redis.call('HMGET', KEYS[fk + 2 * i - 1], 'owner', 'expires_at')
  if f[1] ~= owner or not f[2] or tonumber(f[2]) <= now then return 0 end
end

local batch = cjson.decode(ARGV[5])
for field, value in pairs(batch.hash) do redis.call('HSET', KEYS[1], field, value) end

local ik = fk + 2 * s -- KEYS before the new items
for i = 1, n do
  local item = cjson.decode(ARGV[a + s + i])
  local conv, events = KEYS[ik + 2 * i - 1], KEYS[ik + 2 * i]
  for field, value in pairs(item.hash) do redis.call('HSET', conv, field, value) end
  local id = item.id
  redis.call('SADD', KEYS[fk + 2 * item.source], id)
  redis.call('ZADD', KEYS[6], item.hash.created_at, id)
  redis.call('RPUSH', KEYS[3], id)
  emit(conv, events, KEYS[8], ttl,
       {'event', 'progress', 'conversion_id', id, 'stage', 'held'})
end
if n > 0 then
  if redis.call('PTTL', KEYS[6]) < 0 then
    redis.call('PEXPIREAT', KEYS[6], expires_at)
  else
    redis.call('PEXPIREAT', KEYS[6], expires_at, 'GT')
  end
end

for _, id in ipairs(cjson.decode(ARGV[a])) do redis.call('RPUSH', KEYS[2], id) end
redis.call('SADD', KEYS[4], batch.id)
redis.call('ZADD', KEYS[5], batch.hash.created_at, batch.id)
-- An open batch must stay listed: a TTL left by an earlier batch's finish is removed (the
-- scheduler keeps it removed while any batch of the owner is open, and sets it again at the end).
redis.call('PERSIST', KEYS[5])

local mk = ik + 2 * n -- KEYS before the active members
local members = {}
for i = 1, m do members[i] = {key = KEYS[mk + i], id = ARGV[a + s + n + i]} end
local ck = mk + m -- KEYS before the candidates
local candidates = {}
for i = 1, r do
  local k = ck + (i - 1) * 4
  candidates[i] = {id = ARGV[a + s + n + m + i], conv = KEYS[k + 1], events = KEYS[k + 2],
                   pending = KEYS[k + 3], sessions = KEYS[k + 4]}
end
release_held(owner, KEYS[7], KEYS[3], KEYS[8], limit, ttl, members, candidates)
return 1
