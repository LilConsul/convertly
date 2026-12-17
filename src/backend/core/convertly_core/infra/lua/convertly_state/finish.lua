-- Fail or cancel a conversion, unpin its source and let it expire at the new `expires_at`
-- (FILE_TTL after finishing; set on the hash before emitting, since `emit` expires the event
-- stream from it), keeping it in the owner's index that long: 1, or 0 when it may not.
-- A worker needs the lease; without a worker ('', the API and the scheduler) any conversion
-- that is not finished yet may be finished, a queued one is also taken off its pending list.
-- Emits a `done` event carrying the status and the errors. The conversion leaves the owner's
-- active set.
-- KEYS: conv:{id}, file:{source}:pins, convs:running, pending:{queue}:{owner},
--       conv:{id}:events, session:{owner}:events, convs:owner:{owner}, convs:active:{owner}
-- ARGV: conv id, status, worker or '', errors (JSON), now, expires_at, session TTL (ms),
--       required status or '' (finish only a conversion that is still in that status)
redis.register_function{function_name = 'finish', callback = function(KEYS, ARGV)
  if ARGV[8] ~= '' and redis.call('HGET', KEYS[1], 'status') ~= ARGV[8] then return 0 end
  if ARGV[3] == '' then
    local status = redis.call('HGET', KEYS[1], 'status')
    if status ~= 'not_started' and status ~= 'in_progress' then return 0 end
  elseif not holds(KEYS[1], ARGV[3]) then
    return 0
  end
  redis.call('HSET', KEYS[1], 'status', ARGV[2], 'errors', ARGV[4], 'finished_at', ARGV[5],
    'expires_at', ARGV[6])
  redis.call('HDEL', KEYS[1], 'queue_position')
  redis.call('SREM', KEYS[2], ARGV[1])
  redis.call('ZREM', KEYS[3], ARGV[1])
  redis.call('LREM', KEYS[4], 0, ARGV[1])
  redis.call('SREM', KEYS[8], ARGV[1])
  redis.call('PEXPIREAT', KEYS[1], ARGV[6])
  keep_listed(KEYS[1], KEYS[7], ARGV[1], ARGV[6])
  emit(KEYS[1], KEYS[5], KEYS[6], ARGV[7],
       {'event', 'done', 'conversion_id', ARGV[1], 'status', ARGV[2], 'errors', ARGV[4]})
  return 1
end}
