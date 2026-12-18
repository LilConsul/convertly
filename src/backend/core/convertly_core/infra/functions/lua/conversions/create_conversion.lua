-- Pin an unexpired file of this owner to a new conversion, create the conversion and queue it
-- at the back of the owner's pending list (the owner joins the round-robin list once):
-- 1 created, 0 when the file is gone, expired or another session's, -2 when the owner already
-- has the limit of active (queued or running) conversions. The active set first drops the
-- members the caller listed whose conversion is gone or finished (`prune_active`); a created
-- conversion joins it and the set lives a session TTL from this create. The owner's index keeps
-- living until the newest conversion expires (`expire_not_before`); finishing functions extend it
-- further. Old entries stay: the list walk drops those whose conversion is gone.
-- Emits a ``progress`` / ``queued`` event.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): owner, now, limit (the active-conversions limit), ttl
--       (session TTL in ms: the session event stream's and the active set's), file {key, pins}
--       (the source), conv {id, key, events, session_events, created_at, expires_at, hash (the
--       conversion hash's fields)}, index (convs:owner), pending (pending:{queue}:{owner}),
--       sessions (pending:{queue}:sessions), active (convs:active:{owner}) and members (the
--       active set as the caller read it: [{id, key = conv:{member}}])
-- Returns: 1 created, 0 when the file is unavailable, -2 at the active-conversion limit.
redis.register_function({
  function_name = "create_conversion",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local conv = a.conv
    if not live_file(a.file.key, a.owner, tonumber(a.now)) then
      return 0
    end
    prune_active(a.active, a.members)
    if redis.call("SCARD", a.active) >= tonumber(a.limit) then
      return -2
    end
    redis.call("SADD", a.active, conv.id)
    redis.call("PEXPIRE", a.active, a.ttl)
    redis.call("SADD", a.file.pins, conv.id)
    set_fields(conv.key, conv.hash)
    redis.call("ZADD", a.index, conv.created_at, conv.id)
    expire_not_before(a.index, conv.expires_at)
    redis.call("RPUSH", a.pending, conv.id)
    join_rotation(a.sessions, a.owner)
    emit(
      conv.key,
      conv.events,
      conv.session_events,
      a.ttl,
      { "event", "progress", "conversion_id", conv.id, "stage", "queued" }
    )
    return 1
  end,
})
