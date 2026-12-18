-- Report progress of a running conversion: 1, or 0 when the worker no longer holds the lease
-- (nothing changes, nothing is emitted). Emits a `progress` event.
-- KEYS: conv:{id}, conv:{id}:events, session:{owner}:events
-- ARGV: conv id, worker, stage, step ('' for none), percent, session TTL (ms)
-- Returns: 1 updated, 0 when the worker no longer holds the lease.
redis.register_function({
  function_name = "progress",
  callback = function(KEYS, ARGV)
    if not holds(KEYS[1], ARGV[2]) then
      return 0
    end
    redis.call("HSET", KEYS[1], "stage", ARGV[3], "percent", ARGV[5])
    local fields = { "event", "progress", "conversion_id", ARGV[1], "stage", ARGV[3], "percent", ARGV[5] }
    if ARGV[4] == "" then
      redis.call("HDEL", KEYS[1], "step")
    else
      redis.call("HSET", KEYS[1], "step", ARGV[4])
      table.insert(fields, "step")
      table.insert(fields, ARGV[4])
    end
    emit(KEYS[1], KEYS[2], KEYS[3], ARGV[6], fields)
    return 1
  end,
})
