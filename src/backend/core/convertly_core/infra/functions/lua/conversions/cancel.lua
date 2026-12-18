-- Cancel a conversion for its owner (see `cancel`): 1 cancelled, 2 requested, -1 already
-- finished, 0 gone (`CancelOutcome`, Python).
-- KEYS: the 8 KEYS of `finish_keys` (Python), indexed by the named map in ARGV[1]
-- ARGV: conv id, now, expires_at (FILE_TTL after now), session TTL (ms)
redis.register_function{function_name = 'cancel', callback = function(KEYS, ARGV)
  local k = cjson.decode(ARGV[1])
  local conv = {id = ARGV[2], key = KEYS[k.conv], pins = KEYS[k.pins],
                running = KEYS[k.running], pending = KEYS[k.pending],
                events = KEYS[k.conv_events], session_events = KEYS[k.session_events],
                index = KEYS[k.conv_index], active = KEYS[k.active]}
  return cancel(conv, ARGV[3], ARGV[4], ARGV[5])
end}
