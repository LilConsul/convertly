-- After the scheduler kicked (or skipped) the head of a session's pending list: pop it, unless
-- the head changed meanwhile (a retry went to the front), then move the session to the back of
-- the round-robin list, or drop it from the list when it has nothing left. Peek, kick, then
-- advance: a scheduler that dies before this kicks the same attempt again, which START skips.
-- KEYS: pending:{queue}:sessions, pending:{queue}:{owner}   ARGV: owner, conv id ('' for none)
-- allow-oom: it only deletes, expires or moves keys, so it runs when Redis is out of memory
-- (maxmemory with noeviction refuses every other function before it starts).
-- Returns: 1 after advancing the session's pending queue.
redis.register_function({
  function_name = "advance",
  callback = function(KEYS, ARGV)
    if ARGV[2] ~= "" and redis.call("LINDEX", KEYS[2], 0) == ARGV[2] then
      redis.call("LPOP", KEYS[2])
    end
    if redis.call("LLEN", KEYS[2]) == 0 then
      redis.call("LREM", KEYS[1], 0, ARGV[1])
    elseif redis.call("LINDEX", KEYS[1], 0) == ARGV[1] then
      redis.call("LMOVE", KEYS[1], KEYS[1], "LEFT", "RIGHT")
    end
    return 1
  end,
  flags = { "allow-oom" },
})
