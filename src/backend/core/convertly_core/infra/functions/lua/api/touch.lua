-- Renew a session if it exists: 1 when renewed, 0 when it is gone.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): session (session:{owner}), now (the `last_seen`, epoch
--       ms), ttl (ms)
-- Returns: 1 renewed, 0 when the session is gone.
redis.register_function({
  function_name = "touch",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    if redis.call("EXISTS", a.session) == 0 then
      return 0
    end
    redis.call("HSET", a.session, "last_seen", a.now)
    redis.call("PEXPIRE", a.session, a.ttl)
    return 1
  end,
})
