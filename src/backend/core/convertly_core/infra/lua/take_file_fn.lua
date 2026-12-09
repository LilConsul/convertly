-- A function other scripts embed: create the file record, index it and take a blob reference.
-- `fields` is the file hash's flat field/value list; `created_at` and `expires_at` are epoch ms.
local function take_file(file_key, owner_key, blob_key, expiry_key, orphan_key,
                         id, created_at, expires_at, sha256, size, fields)
  redis.call('HSET', file_key, unpack(fields))
  redis.call('ZADD', owner_key, created_at, id)
  redis.call('HINCRBY', blob_key, 'refs', 1)
  redis.call('HSETNX', blob_key, 'size', size)
  redis.call('HSETNX', blob_key, 'created_at', created_at)
  redis.call('ZADD', expiry_key, expires_at, id)
  redis.call('ZREM', orphan_key, sha256)
end
