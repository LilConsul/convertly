-- Cancel a conversion for its owner (see `cancel`): 1 cancelled, 2 requested, -1 already
-- finished, 0 gone (`CancelOutcome`, Python).
-- KEYS: the named keys of `conv_keys` (Python), indexed by the map in ARGV[1]
-- ARGV: named KEYS map, conv id, now, expires_at (FILE_TTL after now), session TTL (ms)
-- Returns: 1 cancelled, 2 cancellation requested, -1 already finished, 0 gone.
redis.register_function({
  function_name = "cancel",
  callback = function(KEYS, ARGV)
    local conv = named_keys(KEYS, ARGV[1])
    conv.id = ARGV[2]
    return cancel(conv, ARGV[3], ARGV[4], ARGV[5])
  end,
})
