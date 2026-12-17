-- Store the result, mark the conversion succeeded, unpin its source and let it expire at the
-- new `expires_at` (FILE_TTL after finishing; set on the hash before emitting, since `emit`
-- expires the event stream from it), keeping it in the owner's index that long: 1, or 0
-- when the worker no longer holds the lease (then nothing changes, the result is not stored).
-- Emits a `done` / `succeeded` event. The result counts against the owner's storage quota but
-- is never refused for it: the conversion is done, so it may take the session past the quota.
-- The conversion leaves the owner's active set (the active-conversions limit).
-- KEYS: conv:{id}, the TAKE_FILE keys, file:{source}:pins, convs:running,
--       conv:{id}:events, session:{owner}:events, convs:active:{owner},
--       reuse:{owner}:{reuse_key} when the conversion has a reuse key, and last convs:owner:{owner}
-- ARGV: conv id, worker, now, expires_at, session TTL (ms), the converter's report as JSON
--       ('' when it reported nothing: no `report` field is set), then the TAKE_FILE arguments
--       of the result.
redis.register_function{function_name = 'succeed', callback = function(KEYS, ARGV)
  if not holds(KEYS[1], ARGV[2]) then return 0 end
  take_file(KEYS[2], KEYS[3], KEYS[4], KEYS[5], KEYS[6], KEYS[7],
            ARGV[7], ARGV[8], ARGV[9], ARGV[10], ARGV[11], {unpack(ARGV, 12)})
  redis.call('HSET', KEYS[1], 'status', 'succeeded', 'result_file', ARGV[7],
    'finished_at', ARGV[3], 'percent', 100, 'expires_at', ARGV[4])
  if ARGV[6] ~= '' then redis.call('HSET', KEYS[1], 'report', ARGV[6]) end
  redis.call('HDEL', KEYS[1], 'queue_position', 'step')
  redis.call('SREM', KEYS[8], ARGV[1])
  redis.call('ZREM', KEYS[9], ARGV[1])
  redis.call('SREM', KEYS[12], ARGV[1])
  redis.call('PEXPIREAT', KEYS[1], ARGV[4])
  keep_listed(KEYS[1], KEYS[#KEYS], ARGV[1], ARGV[4])
  if #KEYS == 14 then redis.call('SET', KEYS[13], ARGV[1], 'PXAT', ARGV[4]) end
  emit(KEYS[1], KEYS[10], KEYS[11], ARGV[5],
       {'event', 'done', 'conversion_id', ARGV[1], 'status', 'succeeded', 'result_file', ARGV[7]})
  return 1
end}
