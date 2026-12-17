-- Cancel every unfinished item of a batch at once, so the scheduler never releases one in the
-- middle: its held list is deleted first, then each item is cancelled as `DELETE
-- /conversions/{id}` cancels it (`cancel_at`): held and queued ones at once, running ones get a
-- cancel request. Returns how many are still running (requested).
-- KEYS: batch:{id}:held, then the 8 KEYS of `cancel_args` (scripts.py) per item
-- ARGV: now, expires_at (FILE_TTL after now), session TTL (ms), then the item ids, in the order
--       of their KEYS
-- Runs after emit_fn.lua, keep_listed_fn.lua and cancel_fn.lua (core).
local now, expires_at, ttl = ARGV[1], ARGV[2], ARGV[3]
redis.call('DEL', KEYS[1])
local running = 0
for index = 1, #ARGV - 3 do
  if cancel_at(1 + (index - 1) * 8, ARGV[3 + index], now, expires_at, ttl) == 'requested' then
    running = running + 1
  end
end
return running
