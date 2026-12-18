-- Set the queue position of a conversion that is still waiting; never create a key. A changed
-- position emits a ``progress`` / ``queued`` event carrying it.
-- KEYS: conv:{id}, conv:{id}:events, session:{owner}:events
-- ARGV: position, conversion id, session event stream TTL in ms
-- Returns: 1 updated, 0 when the conversion is no longer waiting.
redis.register_function({
  function_name = "set_position",
  callback = function(KEYS, ARGV)
    if redis.call("HGET", KEYS[1], "status") ~= "not_started" then
      return 0
    end
    local previous = redis.call("HGET", KEYS[1], "queue_position")
    redis.call("HSET", KEYS[1], "queue_position", ARGV[1])
    if previous ~= ARGV[1] then
      emit(
        KEYS[1],
        KEYS[2],
        KEYS[3],
        ARGV[3],
        { "event", "progress", "conversion_id", ARGV[2], "stage", "queued", "queue_position", ARGV[1] }
      )
    end
    return 1
  end,
})
