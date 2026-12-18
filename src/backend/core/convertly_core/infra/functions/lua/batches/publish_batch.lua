-- Record that a batch's items were counted, and publish the counts if they changed: 1
-- published, 0 unchanged.
-- Publishing stores `summary` and appends a `batch` event to the batch's and the session's
-- streams. The count is recorded as `counted_at` (now) and `counted_at_event`: the newest session
-- event the count saw (`seen`), or this script's own `batch` event when nothing else arrived
-- after `seen`, so the scheduler's own event never makes it count again.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): batch {id, key, events}, session_events, summary (as
--       JSON), status, ttl (session TTL, ms), seen ("" for an empty stream) and now
-- Returns: 1 when counts were published, 0 when unchanged.
redis.register_function({
  function_name = "publish_batch",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local batch = a.batch
    local counted = a.seen
    local published = 0
    if redis.call("HGET", batch.key, "summary") ~= a.summary then
      redis.call("HSET", batch.key, "summary", a.summary)
      local fields = { "event", "batch", "batch_id", batch.id, "status", a.status, "summary", a.summary }
      append_event(batch.events, fields)
      local own = append_event(a.session_events, fields)
      redis.call("PEXPIRE", a.session_events, a.ttl)
      local newest = redis.call("XREVRANGE", a.session_events, "+", "-", "COUNT", 2)
      local before = newest[2] and newest[2][1] or ""
      if before == a.seen then
        counted = own
      end
      published = 1
    end
    redis.call("HSET", batch.key, "counted_at_event", counted, "counted_at", a.now)
    return published
  end,
})
