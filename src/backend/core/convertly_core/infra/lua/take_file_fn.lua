-- A function other scripts embed: create the file record, index it, take a blob reference and
-- count its size against the owner's storage quota (`quota_key`), which then lives at least as
-- long as the file. `fields` is the file hash's flat field/value list; `created_at` and
-- `expires_at` are epoch ms.
local function take_file(file_key, owner_key, blob_key, expiry_key, orphan_key, quota_key,
                         id, created_at, expires_at, sha256, size, fields)
  redis.call('HSET', file_key, unpack(fields))
  redis.call('ZADD', owner_key, created_at, id)
  redis.call('HINCRBY', blob_key, 'refs', 1)
  redis.call('HSETNX', blob_key, 'size', size)
  redis.call('HSETNX', blob_key, 'created_at', created_at)
  redis.call('ZADD', expiry_key, expires_at, id)
  redis.call('ZREM', orphan_key, sha256)
  redis.call('HINCRBY', quota_key, 'bytes', size)
  -- GT never sets an expiry on a key without one, so the first take sets it plainly.
  if redis.call('PTTL', quota_key) < 0 then
    redis.call('PEXPIREAT', quota_key, expires_at)
  else
    redis.call('PEXPIREAT', quota_key, expires_at, 'GT')
  end
end

-- `take_file` unless the file would take the owner past `quota` bytes: true taken, false
-- refused. A refused file whose blob nothing else references (no blob:{sha}) puts the blob on
-- blobs:orphan (`orphan_key`), so the cleanup deletes its bytes.
local function take_file_within_quota(quota, file_key, owner_key, blob_key, expiry_key,
                                      orphan_key, quota_key, id, created_at, expires_at, sha256,
                                      size, fields)
  local used = tonumber(redis.call('HGET', quota_key, 'bytes')) or 0
  if used + tonumber(size) > tonumber(quota) then
    if redis.call('EXISTS', blob_key) == 0 then
      redis.call('ZADD', orphan_key, created_at, sha256)
    end
    return false
  end
  take_file(file_key, owner_key, blob_key, expiry_key, orphan_key, quota_key,
            id, created_at, expires_at, sha256, size, fields)
  return true
end
