-- Helpers for file records and their blobs.

-- `orphan_unreferenced` puts the blob `sha256` on blobs:orphan (`orphan_key`, scored `at`) when
-- nothing references it (no blob:{sha}, `blob_key`), so the cleanup deletes its bytes: for a
-- file whose bytes were stored but that was never taken.
local function orphan_unreferenced(blob_key, orphan_key, at, sha256)
  if redis.call("EXISTS", blob_key) == 0 then
    redis.call("ZADD", orphan_key, at, sha256)
  end
end

-- `take_file` creates the file record, indexes it, takes a blob reference and counts its size
-- against the owner's storage quota (`quota_key`), which then lives at least as long as the
-- file. `fields` is the file hash's flat field/value list; `created_at` and `expires_at` are
-- epoch ms.
local function take_file(
  file_key,
  owner_key,
  blob_key,
  expiry_key,
  orphan_key,
  quota_key,
  id,
  created_at,
  expires_at,
  sha256,
  size,
  fields
)
  redis.call("HSET", file_key, unpack(fields))
  redis.call("ZADD", owner_key, created_at, id)
  redis.call("HINCRBY", blob_key, "refs", 1)
  redis.call("HSETNX", blob_key, "size", size)
  redis.call("HSETNX", blob_key, "created_at", created_at)
  redis.call("ZADD", expiry_key, expires_at, id)
  redis.call("ZREM", orphan_key, sha256)
  redis.call("HINCRBY", quota_key, "bytes", size)
  expire_not_before(quota_key, expires_at)
end

-- Take a file from the named argument tree used by SUCCEED.
local function take_file_record(file)
  take_file(
    file.file,
    file.files_owner,
    file.blob,
    file.files_expiry,
    file.blobs_orphan,
    file.quota,
    file.id,
    file.created_at,
    file.expires_at,
    file.sha256,
    file.size,
    file.fields
  )
end

-- `take_file_within_quota` is `take_file` unless the file would take the owner past `quota`
-- bytes: true taken, false refused (its blob orphaned when nothing else references it).
local function take_file_within_quota(
  quota,
  file_key,
  owner_key,
  blob_key,
  expiry_key,
  orphan_key,
  quota_key,
  id,
  created_at,
  expires_at,
  sha256,
  size,
  fields
)
  local used = tonumber(redis.call("HGET", quota_key, "bytes")) or 0
  if used + tonumber(size) > tonumber(quota) then
    orphan_unreferenced(blob_key, orphan_key, created_at, sha256)
    return false
  end
  take_file(
    file_key,
    owner_key,
    blob_key,
    expiry_key,
    orphan_key,
    quota_key,
    id,
    created_at,
    expires_at,
    sha256,
    size,
    fields
  )
  return true
end

-- `live_file` is true when file:{id} (`file_key`) is `owner`'s and unexpired at `now`.
local function live_file(file_key, owner, now)
  local file = redis.call("HMGET", file_key, "owner", "expires_at")
  return file[1] == owner and file[2] and tonumber(file[2]) > now
end
