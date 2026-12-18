-- Fail or cancel a conversion (`finalize`, its `done` event carrying the errors): 1, or 0 when
-- it may not. A worker needs the lease; without a worker ('', the API and the scheduler) any
-- conversion that is not finished yet may be finished, a queued one is also taken off its
-- pending list.
-- KEYS: the 8 KEYS of `finish_keys` (Python, see `conv_at`)
-- ARGV: conv id, status, worker or '', errors (JSON), now, expires_at, session TTL (ms),
--       required status or '' (finish only a conversion that is still in that status)
-- Returns: 1 finished, 0 when it may not be finished.
redis.register_function({
  function_name = "finish",
  callback = function(KEYS, ARGV)
    local status = redis.call("HGET", KEYS[1], "status")
    if ARGV[8] ~= "" and status ~= ARGV[8] then
      return 0
    end
    if ARGV[3] == "" then
      if not is_active(status) then
        return 0
      end
    elseif not holds(KEYS[1], ARGV[3]) then
      return 0
    end
    finalize(
      conv_at(KEYS, 0, ARGV[1]),
      ARGV[2],
      ARGV[6],
      ARGV[7],
      { "errors", ARGV[4], "finished_at", ARGV[5] },
      { "errors", ARGV[4] }
    )
    return 1
  end,
})
