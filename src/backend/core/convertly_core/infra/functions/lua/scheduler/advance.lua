-- After the scheduler kicked (or skipped) the head of a session's pending list: pop it, unless
-- the head changed meanwhile (a retry went to the front), then move the session to the back of
-- the round-robin list, or drop it from the list when it has nothing left. Peek, kick, then
-- advance: a scheduler that dies before this kicks the same attempt again, which START skips.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): sessions (pending:{queue}:sessions), pending
--       (pending:{queue}:{owner}), owner, conv_id ('' for none)
-- allow-oom: it only deletes, expires or moves keys, so it runs when Redis is out of memory
-- (maxmemory with noeviction refuses every other function before it starts).
-- Returns: 1 after advancing the session's pending queue.
redis.register_function({
  function_name = "advance",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    if a.conv_id ~= "" and redis.call("LINDEX", a.pending, 0) == a.conv_id then
      redis.call("LPOP", a.pending)
    end
    if redis.call("LLEN", a.pending) == 0 then
      redis.call("LREM", a.sessions, 0, a.owner)
    elseif redis.call("LINDEX", a.sessions, 0) == a.owner then
      redis.call("LMOVE", a.sessions, a.sessions, "LEFT", "RIGHT")
    end
    return 1
  end,
  flags = { "allow-oom" },
})
