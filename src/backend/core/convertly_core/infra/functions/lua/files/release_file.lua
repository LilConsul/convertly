-- Release a file reference: 1 released, 0 gone or not the owner's, -1 pinned by a conversion
-- (file:{id}:pins) or by a zip batch still unpacking it (file:{id}:unpacking).
-- At 0 references the blob waits in blobs:orphan for the cleanup job. The file's size leaves
-- the owner's storage quota, never below 0: at 0 the key goes (it may already have expired).
-- KEYS: file:{id}, file:{id}:pins, files:expiry, files:owner:{owner}, files:hash:{owner}:{sha},
--       blob:{sha}, blobs:orphan, quota:{owner}, file:{id}:unpacking
-- ARGV: id, owner to check ('' skips the check), now, sha256
-- Returns: 1 released, 0 gone or not owned, -1 while pinned.
-- allow-oom: it only deletes, expires or moves keys, so it runs when Redis is out of memory
-- (maxmemory with noeviction refuses every other function before it starts).
redis.register_function({
  function_name = "release_file",
  callback = function(KEYS, ARGV)
    local owner = redis.call("HGET", KEYS[1], "owner")
    if not owner then
      return 0
    end
    if ARGV[2] ~= "" and owner ~= ARGV[2] then
      return 0
    end
    if redis.call("SCARD", KEYS[2]) > 0 or redis.call("SCARD", KEYS[9]) > 0 then
      return -1
    end
    local size = tonumber(redis.call("HGET", KEYS[1], "size")) or 0
    redis.call("DEL", KEYS[1])
    redis.call("ZREM", KEYS[3], ARGV[1])
    redis.call("ZREM", KEYS[4], ARGV[1])
    if redis.call("GET", KEYS[5]) == ARGV[1] then
      redis.call("DEL", KEYS[5])
    end
    if redis.call("HINCRBY", KEYS[6], "refs", -1) <= 0 then
      redis.call("ZADD", KEYS[7], ARGV[3], ARGV[4])
    end
    if redis.call("HINCRBY", KEYS[8], "bytes", -size) <= 0 then
      redis.call("DEL", KEYS[8])
    end
    return 1
  end,
  flags = { "allow-oom" },
})
