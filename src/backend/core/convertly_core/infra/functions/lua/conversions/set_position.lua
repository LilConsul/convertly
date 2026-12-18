-- Set the queue position of a conversion that is still waiting; never create a key. A changed
-- position emits a ``progress`` / ``queued`` event carrying it.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): conv {id, key, events, session_events}, position, ttl
--       (session event stream TTL, ms)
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
    if previous ~= a.position then
      emit(
        conv.key,
        conv.events,
        conv.session_events,
        a.ttl,
        { "event", "progress", "conversion_id", conv.id, "stage", "queued", "queue_position", a.position }
      )
    end
    return 1
  end,
})
