-- Set the queue position and estimated start of a conversion that is still waiting; never
-- create a key. A changed position emits a ``progress`` / ``queued`` event carrying both (the
-- estimate alone changing emits nothing: it moves every tick).
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): conv {id, key, events, session_events}, position,
--       estimated_start (epoch ms, '' when unknown), ttl (session event stream TTL, ms)
-- Returns: 1 updated, 0 when the conversion is no longer waiting.
redis.register_function({
  function_name = "set_position",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local conv = a.conv
    if redis.call("HGET", conv.key, "status") ~= "not_started" then
      return 0
    end
    local previous = redis.call("HGET", conv.key, "queue_position")
    redis.call("HSET", conv.key, "queue_position", a.position)
    if a.estimated_start ~= "" then
      redis.call("HSET", conv.key, "estimated_start", a.estimated_start)
    else
      redis.call("HDEL", conv.key, "estimated_start")
    end
    if previous ~= a.position then
      local event = { "event", "progress", "conversion_id", conv.id, "stage", "queued", "queue_position", a.position }
      if a.estimated_start ~= "" then
        event[#event + 1] = "estimated_start"
        event[#event + 1] = a.estimated_start
      end
      emit(conv.key, conv.events, conv.session_events, a.ttl, event)
    end
    return 1
  end,
})
