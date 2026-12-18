-- Fail or cancel a conversion (`finalize`, its `done` event carrying the errors): 1, or 0 when
-- it may not. A worker needs the lease; without a worker ('', the API and the scheduler) any
-- conversion that is not finished yet may be finished, a queued one is also taken off its
-- pending list.
-- KEYS: the named keys of `conv_keys` (Python), indexed by the map in ARGV[1]
-- ARGV: named KEYS map, conv id, status, worker or '', errors (JSON), now, expires_at,
--       session TTL (ms), required status or '' (finish only a conversion still in that status)
-- Returns: 1 finished, 0 when it may not be finished.
redis.register_function({
  function_name = "finish",
  callback = function(KEYS, ARGV)
    local conv = named_keys(KEYS, ARGV[1])
    conv.id = ARGV[2]
    local status = redis.call("HGET", conv.key, "status")
    if ARGV[9] ~= "" and status ~= ARGV[9] then
      return 0
    end
    if ARGV[4] == "" then
      if not is_active(status) then
        return 0
      end
    elseif not holds(conv.key, ARGV[4]) then
      return 0
    end
    finalize(conv, ARGV[3], ARGV[7], ARGV[8], { "errors", ARGV[5], "finished_at", ARGV[6] }, { "errors", ARGV[5] })
    return 1
  end,
})
