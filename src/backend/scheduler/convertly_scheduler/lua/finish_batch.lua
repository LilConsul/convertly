-- Set a batch's final status once every item finished: 1, or 0 when it is already final (a
-- second scheduler tick, or a copy of this one, changes nothing).
-- Stores the status, `finished_at`, `expires_at` and the final summary; its held list (empty by
-- now) is deleted and its item list expires with the batch, which then ends like any other
-- (`end_batch`, core): a zip batch stops pinning its zip (for any other batch KEYS[8] is a set
-- that never exists).
-- KEYS: batch:{id}, batch:{id}:items, batch:{id}:held, batch:{id}:events, batches:open,
--       batches:owner:{owner}, session:{owner}:events, file:{zip}:pins
-- ARGV: batch id, final status, finished_at, expires_at, session TTL (ms), the summary as JSON
-- Runs after end_batch_fn.lua (core).
if redis.call('HGET', KEYS[1], 'status') ~= 'in_progress' then return 0 end
redis.call('HSET', KEYS[1], 'status', ARGV[2], 'finished_at', ARGV[3], 'expires_at', ARGV[4],
  'summary', ARGV[6])
redis.call('DEL', KEYS[3])
redis.call('PEXPIREAT', KEYS[2], ARGV[4])
end_batch(KEYS[1], KEYS[4], KEYS[5], KEYS[6], KEYS[7], KEYS[8], ARGV[1], ARGV[2], ARGV[4], ARGV[5])
return 1
