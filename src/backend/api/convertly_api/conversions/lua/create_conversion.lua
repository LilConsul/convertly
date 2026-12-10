-- Pin an unexpired file of this owner to a new conversion, create the conversion and queue it
-- at the back of the owner's pending list (the owner joins the round-robin list once):
-- 1 created, 0 when the file is gone, expired or another session's. The owner's index keeps
-- living until the newest conversion expires (GT never sets a TTL on a key without one, so the
-- first conversion sets it plainly) and drops entries older than the file lifetime.
-- Emits a ``progress`` / ``queued`` event.
-- KEYS: file:{id}, file:{id}:pins, conv:{id}, convs:owner, pending:{queue}:{owner},
-- pending:{queue}:sessions, conv:{id}:events, session:{owner}:events
-- ARGV: owner, now, conversion id, created_at, expires_at, cutoff (now - file lifetime),
-- session event stream TTL in ms, then the conversion hash's field/value pairs.
-- Runs after join_rotation_fn.lua and emit_fn.lua (core).
local f = redis.call('HMGET', KEYS[1], 'owner', 'expires_at')
if f[1] ~= ARGV[1] or not f[2] or tonumber(f[2]) <= tonumber(ARGV[2]) then return 0 end
redis.call('SADD', KEYS[2], ARGV[3])
redis.call('HSET', KEYS[3], unpack(ARGV, 8))
redis.call('ZADD', KEYS[4], ARGV[4], ARGV[3])
if redis.call('PTTL', KEYS[4]) < 0 then
  redis.call('PEXPIREAT', KEYS[4], ARGV[5])
else
  redis.call('PEXPIREAT', KEYS[4], ARGV[5], 'GT')
end
redis.call('ZREMRANGEBYSCORE', KEYS[4], '-inf', '(' .. ARGV[6])
redis.call('RPUSH', KEYS[5], ARGV[3])
join_rotation(KEYS[6], ARGV[1])
emit(KEYS[3], KEYS[7], KEYS[8], ARGV[7],
     {'event', 'progress', 'conversion_id', ARGV[3], 'stage', 'queued'})
return 1
