-- Fail or cancel a conversion (`finalize`, its `done` event carrying the errors): 1, or 0 when
-- it may not. A worker needs the lease; without a worker ('', the API and the scheduler) any
-- conversion that is not finished yet may be finished, a queued one is also taken off its
-- pending list.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): conv {id, ...`conv_keys`}, status, worker,
--       required_status, errors, now, expires_at, ttl
-- Returns: 1 finished, 0 when it may not be finished.
redis.register_function({
  function_name = "finish",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local conv = a.conv
    local status = redis.call("HGET", conv.key, "status")
    if a.required_status ~= "" and status ~= a.required_status then
      return 0
    end
    if a.worker == "" then
      if not is_active(status) then
        return 0
      end
    elseif not holds(conv.key, a.worker) then
      return 0
    end
    finalize(conv, a.status, a.expires_at, a.ttl, { "errors", a.errors, "finished_at", a.now }, { "errors", a.errors })
    return 1
  end,
})
