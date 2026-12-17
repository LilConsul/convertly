-- Cancel a conversion for its owner (see `cancel`): 'cancelled', 'requested', or the
-- finished status it has ('' when the conversion is gone).
-- KEYS: conv:{id}, file:{source}:pins, convs:running, pending:{queue}:{owner},
--       conv:{id}:events, session:{owner}:events, convs:owner:{owner}, convs:active:{owner}
-- ARGV: conv id, now, expires_at (FILE_TTL after now), session TTL (ms)
redis.register_function{function_name = 'cancel', callback = function(KEYS, ARGV)
  return cancel_at(KEYS, 0, ARGV[1], ARGV[2], ARGV[3], ARGV[4])
end}
