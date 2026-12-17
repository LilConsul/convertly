-- Cancel every unfinished item of a batch at once, so the scheduler never releases one in the
-- middle: its held list is deleted first, then each item is cancelled as `DELETE
-- /conversions/{id}` cancels it (`cancel_at`): held and queued ones at once, running ones get a
-- cancel request. Returns how many are still running (requested).
-- KEYS: batch:{id}:held, then the 8 KEYS of `cancel_args` (Python) per item
-- ARGV: now, expires_at (FILE_TTL after now), session TTL (ms), then the item ids, in the order
--       of their KEYS
redis.register_function{function_name = 'cancel_batch', callback = function(KEYS, ARGV)
  local now, expires_at, ttl = ARGV[1], ARGV[2], ARGV[3]
  redis.call('DEL', KEYS[1])
  local running = 0
  for index = 1, #ARGV - 3 do
    local base = 1 + (index - 1) * 8
    if cancel_at(KEYS, base, ARGV[3 + index], now, expires_at, ttl) == 'requested' then
      running = running + 1
    end
  end
  return running
end}
