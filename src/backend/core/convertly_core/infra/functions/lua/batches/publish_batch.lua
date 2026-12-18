-- Record that a batch's items were counted, and publish the counts if they changed: 1
-- published, 0 unchanged.
-- Publishing stores `summary` and appends a `batch` event to the batch's and the session's
-- streams. The count is recorded as `counted_at` (now) and `counted_at_event`: the newest session
-- event the count saw (`seen`), or this script's own `batch` event when nothing else arrived
-- after `seen`, so the scheduler's own event never makes it count again.
-- KEYS: batch:{id}, batch:{id}:events, session:{owner}:events
-- ARGV: the summary as JSON, batch id, status, session TTL (ms), seen ("" for an empty stream),
--       now
-- Returns: 1 when counts were published, 0 when unchanged.
redis.register_function({
  function_name = "publish_batch",
  callback = function(KEYS, ARGV)
    local batch_key, batch_events, session_events = KEYS[1], KEYS[2], KEYS[3]
    local summary, batch_id, status, ttl, seen, now = ARGV[1], ARGV[2], ARGV[3], ARGV[4], ARGV[5], ARGV[6]
    local counted = seen
    local published = 0
    if redis.call("HGET", batch_key, "summary") ~= summary then
      redis.call("HSET", batch_key, "summary", summary)
      local fields = { "event", "batch", "batch_id", batch_id, "status", status, "summary", summary }
      append_event(batch_events, fields)
      local own = append_event(session_events, fields)
      redis.call("PEXPIRE", session_events, ttl)
      local newest = redis.call("XREVRANGE", session_events, "+", "-", "COUNT", 2)
      local before = newest[2] and newest[2][1] or ""
      if before == seen then
        counted = own
      end
      published = 1
    end
    redis.call("HSET", batch_key, "counted_at_event", counted, "counted_at", now)
    return published
  end,
})
