-- Put a running conversion back at the front of its session's pending list, `attempts` kept,
-- its progress cleared (`worker`, `percent`, `step`, `started_at`; the stage is `queued`) and
-- the session on the round-robin list if it is not there: 1, or 0 without the lease.
-- Emits a `progress` / `queued` event.
-- KEYS: conv:{id}, convs:running, pending:{queue}:{owner}, pending:{queue}:sessions,
--       conv:{id}:events, session:{owner}:events
-- ARGV: conv id, worker or '', owner, session TTL (ms)
-- Returns: 1 requeued, 0 when the worker does not hold the lease.
redis.register_function({
  function_name = "requeue",
  callback = function(KEYS, ARGV)
    if not holds(KEYS[1], ARGV[2]) then
      return 0
    end
    redis.call("HSET", KEYS[1], "status", "not_started", "stage", "queued")
    redis.call("HDEL", KEYS[1], "worker", "percent", "step", "started_at")
    redis.call("ZREM", KEYS[2], ARGV[1])
    redis.call("LPUSH", KEYS[3], ARGV[1])
    join_rotation(KEYS[4], ARGV[3])
    emit(KEYS[1], KEYS[5], KEYS[6], ARGV[4], { "event", "progress", "conversion_id", ARGV[1], "stage", "queued" })
    return 1
  end,
})
