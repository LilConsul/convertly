-- Record that the unpack task of a zip batch was queued, while the batch is still unpacking and
-- not yet marked; a batch that moved on (unpacked, cancelled, failed) is left untouched.
-- KEYS: batch:{id}
-- ARGV: now (ms)
-- Returns: 1 marked, 0 when the batch already moved on or was marked.
redis.register_function({
  function_name = "mark_kicked",
  callback = function(KEYS, ARGV)
    if redis.call("HGET", KEYS[1], "status") ~= "unpacking" then
      return 0
    end
    if redis.call("HEXISTS", KEYS[1], "kicked_at") == 1 then
      return 0
    end
    redis.call("HSET", KEYS[1], "kicked_at", ARGV[1])
    return 1
  end,
})
