-- Release a file reference: 1 released, 0 gone or not the owner's, -1 pinned by a conversion
-- (file:{id}:pins) or by a zip batch still unpacking it (file:{id}:unpacking).
-- At 0 references the blob waits in blobs:orphan for the cleanup job. The file's size leaves
-- the owner's storage quota, never below 0: at 0 the key goes (it may already have expired).
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): id, owner (to check; '' skips the check), now, sha256,
--       file, pins, unpacking, files_expiry, files_owner (index), files_hash, blob, blobs_orphan
--       and quota (quota:{owner})
-- Returns: 1 released, 0 gone or not owned, -1 while pinned.
-- allow-oom: it only deletes, expires or moves keys, so it runs when Redis is out of memory
-- (maxmemory with noeviction refuses every other function before it starts).
redis.register_function({
  function_name = "release_file",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local owner = redis.call("HGET", a.file, "owner")
    if not owner then
      return 0
    end
    if a.owner ~= "" and owner ~= a.owner then
      return 0
    end
    if redis.call("SCARD", a.pins) > 0 or redis.call("SCARD", a.unpacking) > 0 then
      return -1
    end
    local size = tonumber(redis.call("HGET", a.file, "size")) or 0
    redis.call("DEL", a.file)
    redis.call("ZREM", a.files_expiry, a.id)
    redis.call("ZREM", a.files_owner, a.id)
    if redis.call("GET", a.files_hash) == a.id then
      redis.call("DEL", a.files_hash)
    end
    if redis.call("HINCRBY", a.blob, "refs", -1) <= 0 then
      redis.call("ZADD", a.blobs_orphan, a.now, a.sha256)
    end
    if redis.call("HINCRBY", a.quota, "bytes", -size) <= 0 then
      redis.call("DEL", a.quota)
    end
    return 1
  end,
  flags = { "allow-oom" },
})
