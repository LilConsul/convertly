-- End a batch that cannot finish unpacking (the worker failed it, the owner cancelled it, the
-- scheduler timed it out): 1, or 0 when it is no longer `unpacking` (a second caller, or the
-- worker got there first, changes nothing).
-- Stores the final status, `error` (when given), `finished_at` and `expires_at`; the batch's keys
-- expire then; it leaves `batches:open`; the owner's batch index lives at least as long; the
-- batch's pin on the zip is dropped. Emits `done` to the batch's stream and `batch_done` to the
-- session's, with the fields `finish_batch.lua` uses.
-- KEYS: batch:{id}, batch:{id}:events, batches:open, batches:owner:{owner},
--       session:{owner}:events, file:{zip}:pins
-- ARGV: batch id, final status, the error as JSON ('' for none), finished_at, expires_at,
--       session TTL (ms)
-- The MAXLEN placeholder is filled in from EVENTS_MAXLEN in scripts.py when the module loads.
if redis.call('HGET', KEYS[1], 'status') ~= 'unpacking' then return 0 end
redis.call('HSET', KEYS[1], 'status', ARGV[2], 'finished_at', ARGV[4], 'expires_at', ARGV[5])
if ARGV[3] ~= '' then redis.call('HSET', KEYS[1], 'error', ARGV[3]) end
redis.call('SREM', KEYS[3], ARGV[1])
redis.call('SREM', KEYS[6], ARGV[1])
redis.call('XADD', KEYS[2], 'MAXLEN', '~', {{EVENTS_MAXLEN}}, '*',
  'event', 'done', 'batch_id', ARGV[1], 'status', ARGV[2])
redis.call('XADD', KEYS[5], 'MAXLEN', '~', {{EVENTS_MAXLEN}}, '*',
  'event', 'batch_done', 'batch_id', ARGV[1], 'status', ARGV[2])
redis.call('PEXPIRE', KEYS[5], ARGV[6])
redis.call('PEXPIREAT', KEYS[1], ARGV[5])
redis.call('PEXPIREAT', KEYS[2], ARGV[5])
if redis.call('PTTL', KEYS[4]) < 0 then
  redis.call('PEXPIREAT', KEYS[4], ARGV[5])
else
  redis.call('PEXPIREAT', KEYS[4], ARGV[5], 'GT')
end
return 1
