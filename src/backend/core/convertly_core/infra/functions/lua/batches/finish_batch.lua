-- Set a batch's final status once every item finished: 1, or 0 when it is already final (a
-- second scheduler tick, or a copy of this one, changes nothing).
-- Stores the status, `finished_at`, `expires_at` and the final summary; its held list (empty by
-- now) is deleted and its item list expires with the batch, which then ends like any other
-- (`end_batch`): it leaves `batches:open` and the owner's open batches, emits `done` to
-- the batch's stream and `batch_done` to the session's.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): batch (see `end_batch`), items (batch:{id}:items), held
--       (batch:{id}:held), status (the final one), now (the `finished_at`), expires_at, ttl
--       (session TTL, ms) and summary (as JSON)
-- Returns: 1 finished, 0 when the batch is not in progress.
redis.register_function({
  function_name = "finish_batch",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local batch = a.batch
    if redis.call("HGET", batch.key, "status") ~= "in_progress" then
      return 0
    end
    redis.call(
      "HSET",
      batch.key,
      "status",
      a.status,
      "finished_at",
      a.now,
      "expires_at",
      a.expires_at,
      "summary",
      a.summary
    )
    redis.call("DEL", a.held)
    redis.call("PEXPIREAT", a.items, a.expires_at)
    end_batch(batch, a.status, a.expires_at, a.ttl)
    return 1
  end,
})
