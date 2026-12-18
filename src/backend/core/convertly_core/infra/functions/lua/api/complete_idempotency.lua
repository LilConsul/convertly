-- Mark a claimed key ``done`` with its conversion and give it its full TTL; a key that already
-- expired stays gone.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): idem (idem:{owner}:{key}), conv_id, ttl (ms)
-- Returns: 1 when completed, 0 when the key is gone.
redis.register_function({
  function_name = "complete_idempotency",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    if redis.call("EXISTS", a.idem) == 0 then
      return 0
    end
    redis.call("HSET", a.idem, "state", "done", "conv_id", a.conv_id)
    redis.call("PEXPIRE", a.idem, a.ttl)
    return 1
  end,
})
