-- Set a batch's final status once every item finished: 1, or 0 when it is already final (a
-- second scheduler tick, or a copy of this one, changes nothing).
-- Stores the status, `finished_at`, `expires_at` and the final summary; the batch's keys expire
-- with its latest item; it leaves `batches:open`; its held list (empty by now) is deleted; the
-- owner's batch index lives at least as long. Emits `done` to the batch's stream and
-- `batch_done` to the session's. A zip batch stops pinning its zip (the batch id leaves the
-- zip's pin set; for any other batch KEYS[8] is a set that never exists, so this does nothing).
-- KEYS: batch:{id}, batch:{id}:items, batch:{id}:held, batch:{id}:events, batches:open,
--       batches:owner:{owner}, session:{owner}:events, file:{zip}:pins
-- ARGV: batch id, final status, finished_at, expires_at, session TTL (ms), the summary as JSON
local status = redis.call('HGET', KEYS[1], 'status')
if status ~= 'in_progress' then return 0 end
redis.call('HSET', KEYS[1], 'status', ARGV[2], 'finished_at', ARGV[3], 'expires_at', ARGV[4],
  'summary', ARGV[6])
redis.call('DEL', KEYS[3])
redis.call('SREM', KEYS[5], ARGV[1])
redis.call('SREM', KEYS[8], ARGV[1])
redis.call('XADD', KEYS[4], 'MAXLEN', '~', {{EVENTS_MAXLEN}}, '*',
  'event', 'done', 'batch_id', ARGV[1], 'status', ARGV[2])
redis.call('XADD', KEYS[7], 'MAXLEN', '~', {{EVENTS_MAXLEN}}, '*',
  'event', 'batch_done', 'batch_id', ARGV[1], 'status', ARGV[2])
redis.call('PEXPIRE', KEYS[7], ARGV[5])
for i = 1, 4 do
  if i ~= 3 then redis.call('PEXPIREAT', KEYS[i], ARGV[4]) end
end
if redis.call('PTTL', KEYS[6]) < 0 then
  redis.call('PEXPIREAT', KEYS[6], ARGV[4])
else
  redis.call('PEXPIREAT', KEYS[6], ARGV[4], 'GT')
end
return 1
