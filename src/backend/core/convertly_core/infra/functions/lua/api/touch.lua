-- Renew a session if it exists: 1 when renewed, 0 when it is gone.
-- KEYS: session:{owner}   ARGV: last_seen (epoch ms), ttl (ms)
-- Returns: 1 renewed, 0 when the session is gone.
redis.register_function({
  function_name = "touch",
  callback = function(KEYS, ARGV)
    if redis.call("EXISTS", KEYS[1]) == 0 then
      return 0
    end
    redis.call("HSET", KEYS[1], "last_seen", ARGV[1])
    redis.call("PEXPIRE", KEYS[1], ARGV[2])
    return 1
  end,
})
