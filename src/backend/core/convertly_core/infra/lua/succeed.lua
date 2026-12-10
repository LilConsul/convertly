-- Store the result, mark the conversion succeeded, unpin its source and let it expire at the
-- new `expires_at` (FILE_TTL after finishing; set on the hash before emitting, since `emit`
-- expires the event stream from it), keeping it in the owner's index that long: 1, or 0
-- when the worker no longer holds the lease (then nothing changes, the result is not stored).
-- Emits a `done` / `succeeded` event. Runs after emit_fn.lua, take_file_fn.lua, holds_fn.lua
-- and keep_listed_fn.lua.
-- KEYS: conv:{id}, the TAKE_FILE keys, file:{source}:pins, convs:running,
--       conv:{id}:events, session:{owner}:events,
--       reuse:{owner}:{reuse_key} when the conversion has a reuse key, and last convs:owner:{owner}
-- ARGV: conv id, worker, now, expires_at, session TTL (ms), then the TAKE_FILE arguments of
--       the result.
if not holds(KEYS[1], ARGV[2]) then return 0 end
take_file(KEYS[2], KEYS[3], KEYS[4], KEYS[5], KEYS[6],
          ARGV[6], ARGV[7], ARGV[8], ARGV[9], ARGV[10], {unpack(ARGV, 11)})
redis.call('HSET', KEYS[1], 'status', 'succeeded', 'result_file', ARGV[6],
  'finished_at', ARGV[3], 'percent', 100, 'expires_at', ARGV[4])
redis.call('HDEL', KEYS[1], 'queue_position', 'step')
redis.call('SREM', KEYS[7], ARGV[1])
redis.call('ZREM', KEYS[8], ARGV[1])
redis.call('PEXPIREAT', KEYS[1], ARGV[4])
keep_listed(KEYS[1], KEYS[#KEYS], ARGV[1], ARGV[4])
if #KEYS == 12 then redis.call('SET', KEYS[11], ARGV[1], 'PXAT', ARGV[4]) end
emit(KEYS[1], KEYS[9], KEYS[10], ARGV[5],
     {'event', 'done', 'conversion_id', ARGV[1], 'status', 'succeeded', 'result_file', ARGV[6]})
return 1
