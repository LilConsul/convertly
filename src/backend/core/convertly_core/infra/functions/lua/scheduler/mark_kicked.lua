-- Record that the unpack task of a zip batch was queued, while the batch is still unpacking and
-- not yet marked; a batch that moved on (unpacked, cancelled, failed) is left untouched.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): batch (batch:{id}), now (ms)
-- Returns: 1 marked, 0 when the batch already moved on or was marked.
redis.register_function({
  function_name = "mark_kicked",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    if redis.call("HGET", a.batch, "status") ~= "unpacking" then
      return 0
    end
    if redis.call("HEXISTS", a.batch, "kicked_at") == 1 then
      return 0
    end
    redis.call("HSET", a.batch, "kicked_at", a.now)
    return 1
  end,
})
