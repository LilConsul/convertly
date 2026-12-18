-- Release a queue message a dead stream consumer held: ack it and, when its attempt never
-- started (`not_started` with `attempts == attempt - 1`) and the conversion is not on its
-- pending list, put it back at the front of that list (and the session in rotation), or nothing
-- would ever run it again. 1 put back, 0 only acked.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): stream (queue:{queue}), group (consumer group),
--       message_id, attempt, owner, conv {id, key}, pending (pending:{queue}:{owner}) and
--       sessions (pending:{queue}:sessions)
-- Returns: 1 when put back on the pending list, 0 when only acknowledged.
redis.register_function({
  function_name = "repend",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local conv = a.conv
    local put_back = 0
    local attempts = tonumber(redis.call("HGET", conv.key, "attempts") or "0")
    if
      redis.call("HGET", conv.key, "status") == "not_started"
      and attempts == tonumber(a.attempt) - 1
      and not redis.call("LPOS", a.pending, conv.id)
    then
      redis.call("LPUSH", a.pending, conv.id)
      join_rotation(a.sessions, a.owner)
      put_back = 1
    end
    redis.call("XACK", a.stream, a.group, a.message_id)
    return put_back
  end,
})
