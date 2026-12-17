-- Set a batch's final status once every item finished: 1, or 0 when it is already final (a
-- second scheduler tick, or a copy of this one, changes nothing).
-- Stores the status, `finished_at`, `expires_at` and the final summary; the batch's keys expire
-- with its latest item; it leaves `batches:open` and the owner's open batches; its held list
-- (empty by now) is deleted; the owner's batch index lives at least as long. Emits `done` to
-- the batch's stream and `batch_done` to the session's.
-- KEYS: batch:{id}, batch:{id}:items, batch:{id}:held, batch:{id}:events, batches:open,
--       batches:owner:{owner}, session:{owner}:events, batches:open:{owner}
-- ARGV: batch id, final status, finished_at, expires_at, session TTL (ms), the summary as JSON
-- Runs after emit_fn.lua and keep_listed_fn.lua (core).
local batch_id, status, expires_at = ARGV[1], ARGV[2], ARGV[4]
if redis.call('HGET', KEYS[1], 'status') ~= 'in_progress' then return 0 end
redis.call('HSET', KEYS[1], 'status', status, 'finished_at', ARGV[3], 'expires_at', expires_at,
  'summary', ARGV[6])
redis.call('DEL', KEYS[3])
redis.call('SREM', KEYS[5], batch_id)
redis.call('SREM', KEYS[8], batch_id)
append_event(KEYS[4], {'event', 'done', 'batch_id', batch_id, 'status', status})
append_event(KEYS[7], {'event', 'batch_done', 'batch_id', batch_id, 'status', status})
redis.call('PEXPIRE', KEYS[7], ARGV[5])
for _, key in ipairs({KEYS[1], KEYS[2], KEYS[4]}) do redis.call('PEXPIREAT', key, expires_at) end
expire_not_before(KEYS[6], expires_at)
return 1
