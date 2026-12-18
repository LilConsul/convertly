-- Pin an unexpired file of this owner to a new conversion, create the conversion and queue it
-- at the back of the owner's pending list (the owner joins the round-robin list once):
-- 1 created, 0 when the file is gone, expired or another session's, -2 when the owner already
-- has the limit of active (queued or running) conversions. The active set first drops the
-- members the caller listed whose conversion is gone or finished (`prune_active`); a created
-- conversion joins it and the set lives a session TTL from this create. The owner's index keeps
-- living until the newest conversion expires (`expire_not_before`); finishing functions extend it
-- further. Old entries stay: the list walk drops those whose conversion is gone.
-- Emits a ``progress`` / ``queued`` event.
-- KEYS: file:{id}, file:{id}:pins, conv:{id}, convs:owner, pending:{queue}:{owner},
-- pending:{queue}:sessions, conv:{id}:events, session:{owner}:events, convs:active:{owner},
-- then conv:{member} of each listed member of the active set
-- ARGV: owner, now, conversion id, created_at, expires_at, session TTL in ms (the session
-- event stream's and the active set's), the active-conversions limit, the number n of listed
-- members, the n member ids (in the order of their KEYS), then the conversion hash's
-- field/value pairs.
-- Returns: 1 created, 0 when the file is unavailable, -2 at the active-conversion limit.
redis.register_function({
  function_name = "create_conversion",
  callback = function(KEYS, ARGV)
    local f = redis.call("HMGET", KEYS[1], "owner", "expires_at")
    if f[1] ~= ARGV[1] or not f[2] or tonumber(f[2]) <= tonumber(ARGV[2]) then
      return 0
    end
    local listed = tonumber(ARGV[8])
    local members = {}
    for index = 1, listed do
      members[index] = { key = KEYS[9 + index], id = ARGV[8 + index] }
    end
    prune_active(KEYS[9], members)
    if redis.call("SCARD", KEYS[9]) >= tonumber(ARGV[7]) then
      return -2
    end
    redis.call("SADD", KEYS[9], ARGV[3])
    redis.call("PEXPIRE", KEYS[9], ARGV[6])
    redis.call("SADD", KEYS[2], ARGV[3])
    redis.call("HSET", KEYS[3], unpack(ARGV, 9 + listed))
    redis.call("ZADD", KEYS[4], ARGV[4], ARGV[3])
    expire_not_before(KEYS[4], ARGV[5])
    redis.call("RPUSH", KEYS[5], ARGV[3])
    join_rotation(KEYS[6], ARGV[1])
    emit(KEYS[3], KEYS[7], KEYS[8], ARGV[6], { "event", "progress", "conversion_id", ARGV[3], "stage", "queued" })
    return 1
  end,
})
