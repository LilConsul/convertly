-- End a batch that cannot finish unpacking (the worker failed it, the owner cancelled it, the
-- scheduler timed it out): 1, or 0 when it is no longer `unpacking` (a second caller, or the
-- worker got there first, changes nothing).
-- Stores the final status, `error` (when given), `finished_at` and `expires_at`, then ends the
-- batch like any other (`end_batch`) and drops its pin on the zip (a batch that went on dropped it
-- when its items were created).
-- KEYS: batch:{id}, batch:{id}:events, batches:open, batches:open:{owner},
--       batches:owner:{owner}, session:{owner}:events, file:{zip}:unpacking
-- ARGV: batch id, final status, the error as JSON ('' for none), finished_at, expires_at,
--       session TTL (ms)
-- Returns: 1 ended, 0 when the batch is no longer unpacking.
redis.register_function({
  function_name = "end_unpack",
  callback = function(KEYS, ARGV)
    if redis.call("HGET", KEYS[1], "status") ~= "unpacking" then
      return 0
    end
    redis.call("HSET", KEYS[1], "status", ARGV[2], "finished_at", ARGV[4], "expires_at", ARGV[5])
    if ARGV[3] ~= "" then
      redis.call("HSET", KEYS[1], "error", ARGV[3])
    end
    redis.call("SREM", KEYS[7], ARGV[1])
    end_batch({
      id = ARGV[1],
      key = KEYS[1],
      events = KEYS[2],
      open = KEYS[3],
      open_owner = KEYS[4],
      index = KEYS[5],
      session_events = KEYS[6],
    }, ARGV[2], ARGV[5], ARGV[6])
    return 1
  end,
})
