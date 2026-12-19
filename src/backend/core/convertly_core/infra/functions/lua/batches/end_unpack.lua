-- End a batch that cannot finish unpacking (the worker failed it, the owner cancelled it, the
-- scheduler timed it out): 1, or 0 when it is no longer `unpacking` (a second caller, or the
-- worker got there first, changes nothing).
-- Stores the final status, `error` (when given), `finished_at` and `expires_at`, then ends the
-- batch like any other (`end_batch`) and drops its pin on the zip (a batch that went on dropped it
-- when its items were created).
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): batch (see `end_batch`), unpacking (file:{zip}:unpacking),
--       status (the final one), error (as JSON, '' for none), now (the `finished_at`),
--       expires_at and ttl (session TTL, ms)
-- Returns: 1 ended, 0 when the batch is no longer unpacking.
redis.register_function({
  function_name = "end_unpack",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local batch = a.batch
    if redis.call("HGET", batch.key, "status") ~= "unpacking" then
      return 0
    end
    redis.call("HSET", batch.key, "status", a.status, "finished_at", a.now, "expires_at", a.expires_at)
    if a.error ~= "" then
      redis.call("HSET", batch.key, "error", a.error)
    end
    redis.call("HDEL", batch.key, "sealed_secrets")
    redis.call("SREM", a.unpacking, batch.id)
    end_batch(batch, a.status, a.expires_at, a.ttl)
    return 1
  end,
})
