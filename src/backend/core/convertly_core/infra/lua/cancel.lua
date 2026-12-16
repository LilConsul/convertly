-- Cancel a conversion for its owner. Queued (`not_started`): cancelled at once, its source
-- unpinned, it taken off its pending list and expiring at the new `expires_at` (set before
-- emitting), kept in the owner's index that long, as FINISH does; returns 'cancelled'. Running:
-- `cancel` is set for its worker to stop it; returns 'requested'. Finished: nothing changes;
-- returns its status ('' when the conversion is gone). Only the queued branch emits a `done` /
-- `cancelled` event; a running one is reported by its worker when it stops.
-- Only the queued branch takes the conversion out of the owner's active set; a running one
-- leaves it when its worker finishes it. Runs after emit_fn.lua and keep_listed_fn.lua.
-- KEYS: conv:{id}, file:{source}:pins, convs:running, pending:{queue}:{owner},
--       conv:{id}:events, session:{owner}:events, convs:owner:{owner}, convs:active:{owner}, secret:{id}
-- ARGV: conv id, now, expires_at (FILE_TTL after now), session TTL (ms)
local status = redis.call('HGET', KEYS[1], 'status')
if not status then return '' end
if status == 'in_progress' then
  redis.call('HSET', KEYS[1], 'cancel', 1)
  return 'requested'
end
if status ~= 'not_started' then return status end
redis.call('HSET', KEYS[1], 'status', 'cancelled', 'errors', '[]', 'finished_at', ARGV[2],
  'expires_at', ARGV[3])
redis.call('HDEL', KEYS[1], 'queue_position')
redis.call('SREM', KEYS[2], ARGV[1])
redis.call('ZREM', KEYS[3], ARGV[1])
redis.call('LREM', KEYS[4], 0, ARGV[1])
redis.call('SREM', KEYS[8], ARGV[1])
redis.call('DEL', KEYS[9])
redis.call('PEXPIREAT', KEYS[1], ARGV[3])
keep_listed(KEYS[1], KEYS[7], ARGV[1], ARGV[3])
emit(KEYS[1], KEYS[5], KEYS[6], ARGV[4],
     {'event', 'done', 'conversion_id', ARGV[1], 'status', 'cancelled', 'errors', '[]'})
return 'cancelled'
