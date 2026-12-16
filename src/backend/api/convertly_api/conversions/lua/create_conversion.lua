-- Pin an unexpired file of this owner to a new conversion, create the conversion and queue it
-- at the back of the owner's pending list (the owner joins the round-robin list once):
-- 1 created, 0 when the file is gone, expired or another session's, -2 when the owner already
-- has the limit of active (queued or running) conversions. The active set first drops the
-- members the caller listed whose conversion is gone or finished, so a lost removal heals
-- itself (a member added since the caller read the set is new, so active); a created
-- conversion joins it and the set lives a session TTL from this create. The owner's index keeps
-- living until the newest conversion expires (GT never sets a TTL on a key without one, so the
-- first conversion sets it plainly); finishing scripts extend it further. Old entries stay: the
-- list walk drops those whose conversion is gone.
-- Emits a ``progress`` / ``queued`` event.
-- KEYS: file:{id}, file:{id}:pins, conv:{id}, convs:owner, pending:{queue}:{owner},
-- pending:{queue}:sessions, conv:{id}:events, session:{owner}:events, convs:active:{owner}, secret:{id},
-- then conv:{member} of each listed member of the active set
-- ARGV: owner, now, conversion id, created_at, expires_at, session TTL in ms (the session
-- event stream's and the active set's), the active-conversions limit, the number n of listed
-- members, sealed secrets or '', secret TTL (s), the n member ids (in key order), then the conversion hash's
-- field/value pairs.
-- Runs after join_rotation_fn.lua and emit_fn.lua (core).
local f = redis.call('HMGET', KEYS[1], 'owner', 'expires_at')
if f[1] ~= ARGV[1] or not f[2] or tonumber(f[2]) <= tonumber(ARGV[2]) then return 0 end
local listed = tonumber(ARGV[8])
for i = 1, listed do
  local status = redis.call('HGET', KEYS[10 + i], 'status')
  if status ~= 'not_started' and status ~= 'in_progress' then
    redis.call('SREM', KEYS[9], ARGV[10 + i])
  end
end
if redis.call('SCARD', KEYS[9]) >= tonumber(ARGV[7]) then return -2 end
if ARGV[9] ~= '' then redis.call('SET', KEYS[10], ARGV[9], 'EX', ARGV[10]) end
redis.call('SADD', KEYS[9], ARGV[3])
redis.call('PEXPIRE', KEYS[9], ARGV[6])
redis.call('SADD', KEYS[2], ARGV[3])
redis.call('HSET', KEYS[3], unpack(ARGV, 11 + listed))
redis.call('ZADD', KEYS[4], ARGV[4], ARGV[3])
if redis.call('PTTL', KEYS[4]) < 0 then
  redis.call('PEXPIREAT', KEYS[4], ARGV[5])
else
  redis.call('PEXPIREAT', KEYS[4], ARGV[5], 'GT')
end
redis.call('RPUSH', KEYS[5], ARGV[3])
join_rotation(KEYS[6], ARGV[1])
emit(KEYS[3], KEYS[7], KEYS[8], ARGV[6],
     {'event', 'progress', 'conversion_id', ARGV[3], 'stage', 'queued'})
return 1
