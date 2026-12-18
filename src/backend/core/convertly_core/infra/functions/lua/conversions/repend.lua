-- Release a queue message a dead stream consumer held: ack it and, when its attempt never
-- started (`not_started` with `attempts == attempt - 1`) and the conversion is not on its
-- pending list, put it back at the front of that list (and the session in rotation), or nothing
-- would ever run it again. 1 put back, 0 only acked.
-- KEYS: queue:{queue}, conv:{id}, pending:{queue}:{owner}, pending:{queue}:sessions
-- ARGV: consumer group, message id, conv id, attempt, owner
-- Returns: 1 when put back on the pending list, 0 when only acknowledged.
redis.register_function({
  function_name = "repend",
  callback = function(KEYS, ARGV)
    local put_back = 0
    local attempts = tonumber(redis.call("HGET", KEYS[2], "attempts") or "0")
    if
      redis.call("HGET", KEYS[2], "status") == "not_started"
      and attempts == tonumber(ARGV[4]) - 1
      and not redis.call("LPOS", KEYS[3], ARGV[3])
    then
      redis.call("LPUSH", KEYS[3], ARGV[3])
      join_rotation(KEYS[4], ARGV[5])
      put_back = 1
    end
    redis.call("XACK", KEYS[1], ARGV[1], ARGV[2])
    return put_back
  end,
})
