-- Put a running conversion back at the front of its session's pending list, `attempts` kept,
-- its progress cleared (`worker`, `percent`, `step`, `started_at`; the stage is `queued`) and
-- the session on the round-robin list if it is not there: 1, or 0 without the lease.
-- Emits a `progress` / `queued` event.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): conv {id, key, events, session_events}, running
--       (convs:running), pending (pending:{queue}:{owner}), sessions (pending:{queue}:sessions),
--       owner, worker ('' skips the lease check), ttl (session TTL, ms), metrics
--       (`metrics_node`)
-- Returns: 1 requeued, 0 when the worker does not hold the lease.
redis.register_function({
  function_name = "requeue",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local conv = a.conv
    if not holds(conv.key, a.worker) then
      return 0
    end
    redis.call("HSET", conv.key, "status", "not_started", "stage", "queued")
    redis.call("HDEL", conv.key, "worker", "percent", "step", "started_at")
    redis.call("ZREM", a.running, conv.id)
    local info = redis.call("HMGET", conv.key, "converter", "queue")
    count(a.metrics.retries, (info[1] or "") .. "|" .. (info[2] or ""))
    redis.call("LPUSH", a.pending, conv.id)
    join_rotation(a.sessions, a.owner)
    emit(
      conv.key,
      conv.events,
      conv.session_events,
      a.ttl,
      { "event", "progress", "conversion_id", conv.id, "stage", "queued" }
    )
    return 1
  end,
})
