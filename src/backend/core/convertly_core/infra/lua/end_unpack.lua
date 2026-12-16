-- End a batch that cannot finish unpacking (the worker failed it, the owner cancelled it, the
-- scheduler timed it out): 1, or 0 when it is no longer `unpacking` (a second caller, or the
-- worker got there first, changes nothing).
-- Stores the final status, `error` (when given), `finished_at` and `expires_at`, then ends the
-- batch like any other (`end_batch`), dropping its pin on the zip.
-- KEYS: batch:{id}, batch:{id}:events, batches:open, batches:owner:{owner},
--       session:{owner}:events, file:{zip}:pins
-- ARGV: batch id, final status, the error as JSON ('' for none), finished_at, expires_at,
--       session TTL (ms)
-- Runs after end_batch_fn.lua.
if redis.call('HGET', KEYS[1], 'status') ~= 'unpacking' then return 0 end
redis.call('HSET', KEYS[1], 'status', ARGV[2], 'finished_at', ARGV[4], 'expires_at', ARGV[5])
if ARGV[3] ~= '' then redis.call('HSET', KEYS[1], 'error', ARGV[3]) end
end_batch(KEYS[1], KEYS[2], KEYS[3], KEYS[4], KEYS[5], KEYS[6], ARGV[1], ARGV[2], ARGV[5], ARGV[6])
return 1
