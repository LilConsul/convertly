-- Report progress of a running conversion: 1, or 0 when the worker no longer holds the lease
-- (nothing changes, nothing is emitted). Emits a `progress` event.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): conv {id, key, events, session_events}, worker, stage,
--       step ('' for none), percent, ttl (session TTL, ms)
-- Returns: 1 updated, 0 when the worker no longer holds the lease.
redis.register_function({
  function_name = "progress",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local conv = a.conv
    if not holds(conv.key, a.worker) then
      return 0
    end
    redis.call("HSET", conv.key, "stage", a.stage, "percent", a.percent)
    local fields = { "event", "progress", "conversion_id", conv.id, "stage", a.stage, "percent", a.percent }
    if a.step == "" then
      redis.call("HDEL", conv.key, "step")
    else
      redis.call("HSET", conv.key, "step", a.step)
      table.insert(fields, "step")
      table.insert(fields, a.step)
    end
    emit(conv.key, conv.events, conv.session_events, a.ttl, fields)
    return 1
  end,
})
