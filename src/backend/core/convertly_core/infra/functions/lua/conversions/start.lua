-- Start the next attempt: 1 started, 0 not this attempt's turn (already ran, a later one is
-- due, or finished), -1 a queued conversion with a cancel request (nothing changes; the caller
-- cancels it). A running one with a cancel request is stopped by its own worker, so a copy of
-- its attempt is skipped like any other duplicate.
-- Emits a `progress` / `converting` event.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): conv {id, key, events, session_events}, running
--       (convs:running), attempt, worker, now, ttl (session TTL, ms), metrics (`metrics_node`)
-- Returns: 1 started, 0 not due, -1 a queued conversion has a cancel request.
redis.register_function({
  function_name = "start",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local conv = a.conv
    local status = redis.call("HGET", conv.key, "status")
    if not is_active(status) then
      return 0
    end
    if status == "not_started" and redis.call("HGET", conv.key, "cancel") == "1" then
      return -1
    end
    local attempts = tonumber(redis.call("HGET", conv.key, "attempts") or "0")
    if attempts ~= tonumber(a.attempt) - 1 then
      return 0
    end
    redis.call(
      "HSET",
      conv.key,
      "status",
      "in_progress",
      "attempts",
      a.attempt,
      "worker",
      a.worker,
      "started_at",
      a.now,
      "stage",
      "converting",
      "percent",
      0
    )
    redis.call("HDEL", conv.key, "queue_position", "estimated_start", "step")
    if tonumber(a.attempt) == 1 then
      -- The wait of a retried attempt would count the earlier run: only the first is observed.
      local m = a.metrics
      local info = redis.call("HMGET", conv.key, "converter", "queue", "queued_at", "created_at")
      local queue = info[2] or ""
      local ms = tonumber(a.now) - tonumber(info[3] or info[4] or a.now)
      observe(m.wait, (info[1] or "") .. "|" .. queue, m.wait_buckets, ms)
      ewma(m.queue, queue .. "|wait_ms", ms, m.weight)
    end
    redis.call("ZADD", a.running, a.now, conv.id)
    emit(
      conv.key,
      conv.events,
      conv.session_events,
      a.ttl,
      { "event", "progress", "conversion_id", conv.id, "stage", "converting", "percent", "0" }
    )
    return 1
  end,
})
