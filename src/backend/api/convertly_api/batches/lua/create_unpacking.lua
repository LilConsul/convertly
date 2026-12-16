-- Store a batch in `unpacking` status, pin its zip file, add it to batches:open and the owner's
-- index: 1, or 0 when the zip is gone, expired or another session's.
-- Does NOT create batch:{id}:items or batch:{id}:held (the worker creates the items later via
-- create_batch.lua, which expects those keys to be absent).
-- KEYS: batch:{id}, file:{zip}:pins, batches:open, batches:owner:{owner}, file:{zip}
-- ARGV: owner, now (epoch ms), batch hash fields as JSON {field: value, ...}, batch id
local owner, now = ARGV[1], tonumber(ARGV[2])

-- Verify the zip file exists and belongs to this session, and is not expired.
local zip_fields = redis.call('HMGET', KEYS[5], 'owner', 'expires_at')
local zip_owner = zip_fields[1]
local zip_expires = zip_fields[2]
if zip_owner ~= owner or not zip_expires or tonumber(zip_expires) <= now then return 0 end

-- Store the batch hash.
local hash = cjson.decode(ARGV[3])
for field, value in pairs(hash) do redis.call('HSET', KEYS[1], field, value) end

-- Pin the zip to this batch so it cannot be deleted while unpacking.
redis.call('SADD', KEYS[2], ARGV[4])

-- Register in the open batches set and the owner's sorted index.
redis.call('SADD', KEYS[3], ARGV[4])
redis.call('ZADD', KEYS[4], hash.created_at, ARGV[4])
-- An open batch must stay listed: remove any TTL so the owner index does not expire.
redis.call('PERSIST', KEYS[4])

return 1
