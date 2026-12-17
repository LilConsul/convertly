-- Create a batch and its items at once, then release as many held items as the owner has free
-- active slots: 1 created; 0 when a source file (or the zip of a batch stored `unpacking`) is gone,
-- expired or another session's; -2 when the owner already has the limit of open (unfinished)
-- batches; 2 when the caller expects the stored batch to have a status and it has another.
-- Nothing is written unless it returns 1.
-- The API creates a file batch (no status expected, the open-batches limit checked), and stores a
-- zip batch `unpacking` with no items yet, which lists itself in its zip's file:{zip}:unpacking
-- so the zip outlives the wait for the worker. The unpacking worker then creates that batch's
-- items, expecting `unpacking`, with no limit (the batch was counted when the API stored it): the
-- batch hash it passes overwrites the status and the other fields it carries (`in_progress`, the
-- skipped pairs, ...) and the batch leaves file:{zip}:unpacking: its items pin their own files.
-- Every new item is a `not_started` conversion with stage `held` and `batch` set: its source is
-- pinned, it joins the owner's index and gets a `progress` / `held` event. Reused items (an
-- earlier succeeded conversion) only take their place in `batch:{id}:items`.
-- KEYS: batch:{id}, batch:{id}:items, batch:{id}:held, batches:open, batches:owner:{owner},
--       convs:owner:{owner}, session:{owner}:events, batches:open:{owner},
--       then file:{id} and file:{id}:pins per source (S of them),
--       then conv:{id} and conv:{id}:events per new item (N),
--       then batch:{id} per listed open batch of the owner (M),
--       then file:{zip} and file:{zip}:unpacking when the batch has a zip,
--       then the KEYS of `release_held_args` (scripts.py) for the first new items
-- ARGV: owner, now, session TTL (ms), the open-batches limit ('' for none), the batch as a JSON
--       object {id, hash = {...}}, the items' latest expires_at, S, N, M, the batch's ordered
--       item ids as a JSON array, the status the stored batch must have ('' for any, also a
--       batch not stored yet), the batch's zip id ('' for none), then the N items (each a JSON
--       object {id, hash = {...}, source = <index of its source, 1-based>}), the M open batch
--       ids, then the ARGV of `release_held_args`
-- Runs after emit_fn.lua, keep_listed_fn.lua, release_held_fn.lua and open_batch_fn.lua (core).
local owner, now, ttl = ARGV[1], tonumber(ARGV[2]), ARGV[3]
local open_limit, expires_at = tonumber(ARGV[4]), ARGV[6]
local source_count, item_count = tonumber(ARGV[7]), tonumber(ARGV[8])
local open_count = tonumber(ARGV[9])
local expect, zip = ARGV[11], ARGV[12]
local source_keys = 8 -- KEYS before the sources
local item_keys = source_keys + 2 * source_count -- KEYS before the new items
local open_keys = item_keys + 2 * item_count -- KEYS before the open batches
local zip_keys = open_keys + open_count -- KEYS before the zip's
local release_keys = zip_keys + (zip ~= '' and 2 or 0) -- KEYS before release_held_args
local item_args = 12 -- ARGV before the items

local batch = cjson.decode(ARGV[5])
local unpacking = batch.hash.status == 'unpacking'

local function live(file_key)
  local file = redis.call('HMGET', file_key, 'owner', 'expires_at')
  return file[1] == owner and file[2] and tonumber(file[2]) > now
end

if expect ~= '' and redis.call('HGET', KEYS[1], 'status') ~= expect then return 2 end
for index = 1, source_count do
  if not live(KEYS[source_keys + 2 * index - 1]) then return 0 end
end
if unpacking and not live(KEYS[zip_keys + 1]) then return 0 end
local listed = {}
for index = 1, open_count do
  listed[index] = {key = KEYS[open_keys + index], id = ARGV[item_args + item_count + index]}
end
if not open_batch({all = KEYS[4], owner = KEYS[8], ttl = ttl}, listed, batch.id, open_limit) then
  return -2
end

for field, value in pairs(batch.hash) do redis.call('HSET', KEYS[1], field, value) end

for index = 1, item_count do
  local item = cjson.decode(ARGV[item_args + index])
  local conv, events = KEYS[item_keys + 2 * index - 1], KEYS[item_keys + 2 * index]
  for field, value in pairs(item.hash) do redis.call('HSET', conv, field, value) end
  redis.call('SADD', KEYS[source_keys + 2 * item.source], item.id)
  redis.call('ZADD', KEYS[6], item.hash.created_at, item.id)
  redis.call('RPUSH', KEYS[3], item.id)
  emit(conv, events, KEYS[7], ttl,
       {'event', 'progress', 'conversion_id', item.id, 'stage', 'held'})
end
if item_count > 0 then expire_not_before(KEYS[6], expires_at) end

for _, item_id in ipairs(cjson.decode(ARGV[10])) do redis.call('RPUSH', KEYS[2], item_id) end
redis.call('ZADD', KEYS[5], batch.hash.created_at, batch.id)
-- An open batch must stay listed: a TTL left by an earlier batch's finish is removed (the
-- scheduler keeps it removed while any batch of the owner is open, and sets it again at the end).
redis.call('PERSIST', KEYS[5])
if unpacking then
  redis.call('SADD', KEYS[zip_keys + 2], batch.id)
elseif zip ~= '' then
  redis.call('SREM', KEYS[zip_keys + 2], batch.id)
end

release_held_at(release_keys, item_args + item_count + open_count)
return 1
