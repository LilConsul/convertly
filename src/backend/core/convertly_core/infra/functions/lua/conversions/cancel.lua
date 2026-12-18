-- Cancel a conversion for its owner (see `cancel`): 1 cancelled, 2 requested, -1 already
-- finished, 0 gone (`CancelOutcome`, Python).
-- KEYS: the named argument tree in ARGV[1] marks conversion keys with `$key`
-- ARGV: one packed argument tree containing the conversion, now, expires_at and TTL
-- Returns: 1 cancelled, 2 cancellation requested, -1 already finished, 0 gone.
redis.register_function({
  function_name = "cancel",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    return cancel(a.conv, a.now, a.expires_at, a.ttl)
  end,
})
