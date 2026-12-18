-- Claim a blob for deletion from disk: 1 claimed (its blob:{sha} and orphan entry are gone, the
-- caller deletes the bytes next), 0 still in use or not due. With a cutoff (the orphan sweep) the
-- blob must have refs <= 0 and have been orphaned at or before the cutoff; a blob back in use is
-- taken off blobs:orphan. Without one ('', reconciliation of a file Redis does not know) it is
-- claimed only while no blob:{sha} exists. Taking a file of the same content (`take_file`) in
-- between raises refs and removes the orphan entry, so it rescues the blob.
-- KEYS: blob:{sha}, blobs:orphan   ARGV: sha256, cutoff (epoch ms) or ''
-- allow-oom: it only deletes, expires or moves keys, so it runs when Redis is out of memory
-- (maxmemory with noeviction refuses every other function before it starts).
-- Returns: 1 claimed for deletion, 0 still in use or not due.
redis.register_function({
  function_name = "claim_orphan",
  callback = function(KEYS, ARGV)
    if ARGV[2] == "" then
      if redis.call("EXISTS", KEYS[1]) == 1 then
        return 0
      end
      redis.call("ZREM", KEYS[2], ARGV[1])
      return 1
    end
    local refs = tonumber(redis.call("HGET", KEYS[1], "refs") or "0")
    if refs > 0 then
      redis.call("ZREM", KEYS[2], ARGV[1])
      return 0
    end
    local score = redis.call("ZSCORE", KEYS[2], ARGV[1])
    if not score or tonumber(score) > tonumber(ARGV[2]) then
      return 0
    end
    redis.call("DEL", KEYS[1])
    redis.call("ZREM", KEYS[2], ARGV[1])
    return 1
  end,
  flags = { "allow-oom" },
})
