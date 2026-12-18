-- Cancel every unfinished item of a batch at once, so the scheduler never releases one in the
-- middle: its held list is deleted first, then each item is cancelled as `DELETE
-- /conversions/{id}` cancels it (`cancel`): held and queued ones at once, running ones get a
-- cancel request. Returns how many are still running (requested).
-- KEYS: batch:{id}:held, then the 8 KEYS of `finish_keys` (Python) per item
-- ARGV: named KEYS map, now, expires_at (FILE_TTL after now), session TTL (ms), then item ids in the order
--       of their KEYS
redis.register_function{function_name = 'cancel_batch', callback = function(KEYS, ARGV)
  local k = cjson.decode(ARGV[1])
  local now, expires_at, ttl = ARGV[2], ARGV[3], ARGV[4]
  redis.call('DEL', KEYS[k.held])
  local running = 0
  for index = 1, #ARGV - 4 do
    local conv = {id = ARGV[4 + index],
                  key = KEYS[k['conv_' .. index]],
                  pins = KEYS[k['pins_' .. index]],
                  running = KEYS[k['running_' .. index]],
                  pending = KEYS[k['pending_' .. index]],
                  events = KEYS[k['conv_events_' .. index]],
                  session_events = KEYS[k['session_events_' .. index]],
                  index = KEYS[k['conv_index_' .. index]],
                  active = KEYS[k['active_' .. index]]}
    if cancel(conv, now, expires_at, ttl) == 2 then running = running + 1 end
  end
  return running
end}
