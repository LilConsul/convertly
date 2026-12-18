-- Cancel a conversion for its owner (see `cancel`): 'cancelled', 'requested', or the
-- finished status it has ('' when the conversion is gone).
-- KEYS: the 8 KEYS of `finish_keys` (Python, see `conv_at`)
-- ARGV: conv id, now, expires_at (FILE_TTL after now), session TTL (ms)
redis.register_function{function_name = 'cancel', callback = function(KEYS, ARGV)
  return cancel(conv_at(KEYS, 0, ARGV[1]), ARGV[2], ARGV[3], ARGV[4])
end}
