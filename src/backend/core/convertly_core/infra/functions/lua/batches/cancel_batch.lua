-- Cancel every unfinished item of a batch at once, so the scheduler never releases one in the
-- middle: its held list is deleted first, then each item is cancelled as `DELETE
-- /conversions/{id}` cancels it (`cancel`): held and queued ones at once, running ones get a
-- cancel request. Returns how many are still running (requested).
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): held (batch:{id}:held), now, expires_at (FILE_TTL
--       after now), ttl (session TTL, ms) and items [{id, ...`conv_keys`}]
-- Returns: the number of items still running and asked to cancel.
redis.register_function({
  function_name = "cancel_batch",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    redis.call("DEL", a.held)
    local running = 0
    for _, conv in ipairs(a.items) do
      if cancel(conv, a.now, a.expires_at, a.ttl) == 2 then
        running = running + 1
      end
    end
    return running
  end,
})
