-- Helpers for file records and their blobs.

-- `file` is the named node of a file being taken (`take_file_node`, Python): the keys `file`,
-- `files_owner`, `blob`, `files_expiry`, `blobs_orphan` and `quota` (quota:{owner}), and the
-- data `id`, `created_at` and `expires_at` (epoch ms), `sha256`, `size` and `fields` (the file
-- hash's flat field/value list).

-- `orphan_unreferenced` puts the blob of `file` on blobs:orphan (scored `created_at`) when
-- nothing references it (no blob:{sha}), so the cleanup deletes its bytes: for a file whose
-- bytes were stored but that was never taken.
local function orphan_unreferenced(file)
  if redis.call("EXISTS", file.blob) == 0 then
    redis.call("ZADD", file.blobs_orphan, file.created_at, file.sha256)
  end
end

-- `take_file` creates the file record, indexes it, takes a blob reference and counts its size
-- against the owner's storage quota, which then lives at least as long as the file.
local function take_file(file)
  redis.call("HSET", file.file, unpack(file.fields))
  redis.call("ZADD", file.files_owner, file.created_at, file.id)
  redis.call("HINCRBY", file.blob, "refs", 1)
  redis.call("HSETNX", file.blob, "size", file.size)
  redis.call("HSETNX", file.blob, "created_at", file.created_at)
  redis.call("ZADD", file.files_expiry, file.expires_at, file.id)
  redis.call("ZREM", file.blobs_orphan, file.sha256)
  redis.call("HINCRBY", file.quota, "bytes", file.size)
  expire_not_before(file.quota, file.expires_at)
end

-- `take_file_within_quota` is `take_file` unless the file would take the owner past `limit`
-- bytes: true taken, false refused (its blob orphaned when nothing else references it).
local function take_file_within_quota(file, limit)
  local used = tonumber(redis.call("HGET", file.quota, "bytes")) or 0
  if used + tonumber(file.size) > tonumber(limit) then
    orphan_unreferenced(file)
    return false
  end
  take_file(file)
  return true
end

-- `live_file` is true when file:{id} (`file_key`) is `owner`'s and unexpired at `now`.
local function live_file(file_key, owner, now)
  local file = redis.call("HMGET", file_key, "owner", "expires_at")
  return file[1] == owner and file[2] and tonumber(file[2]) > now
end
