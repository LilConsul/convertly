-- Set a batch's final status once every item finished: 1, or 0 when it is already final (a
-- second scheduler tick, or a copy of this one, changes nothing).
-- Stores the status, `finished_at`, `expires_at` and the final summary; its held list (empty by
-- now) is deleted and its item list expires with the batch, which then ends like any other
-- (`end_batch`, core): it leaves `batches:open` and the owner's open batches, emits `done` to
-- the batch's stream and `batch_done` to the session's, and a zip batch stops pinning its zip
-- (for any other batch KEYS[9] is a set that never exists).
-- KEYS: batch:{id}, batch:{id}:items, batch:{id}:held, batch:{id}:events, batches:open,
--       batches:open:{owner}, batches:owner:{owner}, session:{owner}:events, file:{zip}:pins
-- ARGV: batch id, final status, finished_at, expires_at, session TTL (ms), the summary as JSON
-- Runs after end_batch_fn.lua (core).
local status, expires_at = ARGV[2], ARGV[4]
if redis.call('HGET', KEYS[1], 'status') ~= 'in_progress' then return 0 end
redis.call('HSET', KEYS[1], 'status', status, 'finished_at', ARGV[3], 'expires_at', expires_at,
  'summary', ARGV[6])
redis.call('DEL', KEYS[3])
redis.call('PEXPIREAT', KEYS[2], expires_at)
end_batch({id = ARGV[1], key = KEYS[1], events = KEYS[4], open = KEYS[5], open_owner = KEYS[6],
           index = KEYS[7], session_events = KEYS[8], pins = KEYS[9]},
          status, expires_at, ARGV[5])
return 1
