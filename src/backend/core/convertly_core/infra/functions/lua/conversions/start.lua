-- Start the next attempt: 1 started, 0 not this attempt's turn (already ran, a later one is
-- due, or finished), -1 a queued conversion with a cancel request (nothing changes; the caller
-- cancels it). A running one with a cancel request is stopped by its own worker, so a copy of
-- its attempt is skipped like any other duplicate.
-- Emits a `progress` / `converting` event.
-- KEYS: conv:{id}, convs:running, conv:{id}:events, session:{owner}:events
-- ARGV: conv id, attempt, worker, now, session TTL (ms)
-- Returns: 1 started, 0 not due, -1 a queued conversion has a cancel request.
redis.register_function({
  function_name = "start",
  callback = function(KEYS, ARGV)
    local status = redis.call("HGET", KEYS[1], "status")
    if not is_active(status) then
      return 0
    end
    if status == "not_started" and redis.call("HGET", KEYS[1], "cancel") == "1" then
      return -1
    end
    local attempts = tonumber(redis.call("HGET", KEYS[1], "attempts") or "0")
    if attempts ~= tonumber(ARGV[2]) - 1 then
      return 0
    end
    redis.call(
      "HSET",
      KEYS[1],
      "status",
      "in_progress",
      "attempts",
      ARGV[2],
      "worker",
      ARGV[3],
      "started_at",
      ARGV[4],
      "stage",
      "converting",
      "percent",
      0
    )
    redis.call("HDEL", KEYS[1], "queue_position", "step")
    redis.call("ZADD", KEYS[2], ARGV[4], ARGV[1])
    emit(
      KEYS[1],
      KEYS[3],
      KEYS[4],
      ARGV[5],
      { "event", "progress", "conversion_id", ARGV[1], "stage", "converting", "percent", "0" }
    )
    return 1
  end,
})
