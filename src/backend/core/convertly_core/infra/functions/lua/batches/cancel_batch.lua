-- Cancel every unfinished item of a batch at once, so the scheduler never releases one in the
-- middle: its held list is deleted first, then each item is cancelled as `DELETE
-- /conversions/{id}` cancels it (`cancel`): held and queued ones at once, running ones get a
-- cancel request. Returns how many are still running (requested).
-- KEYS: named key tree in ARGV[1]: batch:{id}:held and each item's `conv_keys` map
-- ARGV: named KEYS tree, now, expires_at (FILE_TTL after now), session TTL (ms), then item ids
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
