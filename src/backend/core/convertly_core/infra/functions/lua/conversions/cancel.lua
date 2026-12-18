-- Cancel a conversion for its owner (see `cancel`): 1 cancelled, 2 requested, -1 already
-- finished, 0 gone (`CancelOutcome`, Python).
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): conv {id, ...`conv_keys`}, now, expires_at, ttl
-- Returns: 1 cancelled, 2 cancellation requested, -1 already finished, 0 gone.
redis.register_function({
  function_name = "cancel",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    return cancel(a.conv, a.now, a.expires_at, a.ttl)
  end,
})
