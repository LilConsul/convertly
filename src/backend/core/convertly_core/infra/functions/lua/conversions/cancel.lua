-- Cancel a conversion for its owner (see `cancel`): 1 cancelled, 2 requested, -1 already
-- finished, 0 gone (`CancelOutcome`, Python).
-- KEYS: the 8 KEYS of `finish_keys` (Python, see `conv_at`)
-- ARGV: conv id, now, expires_at (FILE_TTL after now), session TTL (ms)
-- Returns: 1 cancelled, 2 cancellation requested, -1 already finished, 0 gone.
redis.register_function({
  function_name = "cancel",
  callback = function(KEYS, ARGV)
    return cancel(conv_at(KEYS, 0, ARGV[1]), ARGV[2], ARGV[3], ARGV[4])
  end,
})
