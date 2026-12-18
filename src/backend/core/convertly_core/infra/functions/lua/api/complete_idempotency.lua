-- Mark a claimed key ``done`` with its conversion and give it its full TTL; a key that already
-- expired stays gone. KEYS: idem:{owner}:{key}   ARGV: conversion id, ttl in ms
-- Returns: 1 when completed, 0 when the key is gone.
redis.register_function({
  function_name = "complete_idempotency",
  callback = function(KEYS, ARGV)
    if redis.call("EXISTS", KEYS[1]) == 0 then
      return 0
    end
    redis.call("HSET", KEYS[1], "state", "done", "conv_id", ARGV[1])
    redis.call("PEXPIRE", KEYS[1], ARGV[2])
    return 1
  end,
})
