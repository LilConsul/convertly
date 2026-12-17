-- Store a batch in `unpacking` status and pin its zip: 1, 0 when the zip is gone, expired or
-- another session's, -2 when the owner already has the limit of open (unfinished) batches.
-- Nothing is written unless it returns 1.
-- The batch counts among the owner's open batches from now on (`open_batch`), joins the owner's
-- index, and its zip is pinned so it cannot expire while it waits to be unpacked.
-- Creates no batch:{id}:items or batch:{id}:held: the unpacking worker creates the items with
-- create_batch.lua (core), expecting `unpacking`.
-- KEYS: batch:{id}, file:{zip}, file:{zip}:pins, batches:open, batches:open:{owner},
--       batches:owner:{owner}, then batch:{id} per listed open batch of the owner (M)
-- ARGV: owner, now, session TTL (ms), the open-batches limit, the batch as a JSON object
--       {id, hash = {...}}, then the M open batch ids
-- Runs after open_batch_fn.lua (core).
local owner, now, ttl, open_limit = ARGV[1], tonumber(ARGV[2]), ARGV[3], tonumber(ARGV[4])
local batch = cjson.decode(ARGV[5])

local zip = redis.call('HMGET', KEYS[2], 'owner', 'expires_at')
if zip[1] ~= owner or not zip[2] or tonumber(zip[2]) <= now then return 0 end

local listed = {}
for index = 1, #ARGV - 5 do listed[index] = {key = KEYS[6 + index], id = ARGV[5 + index]} end
if not open_batch({all = KEYS[4], owner = KEYS[5], ttl = ttl}, listed, batch.id, open_limit) then
  return -2
end

for field, value in pairs(batch.hash) do redis.call('HSET', KEYS[1], field, value) end
redis.call('SADD', KEYS[3], batch.id)
redis.call('ZADD', KEYS[6], batch.hash.created_at, batch.id)
-- An open batch must stay listed: a TTL left by an earlier batch's finish is removed.
redis.call('PERSIST', KEYS[6])
return 1
