-- Drop a convs:running entry whose conversion is not running (finished, requeued or gone):
-- 1 dropped, 0 kept. Checked here, not by the caller, so a START in between keeps its entry.
-- KEYS: conv:{id}, convs:running   ARGV: conv id
-- allow-oom: it only deletes, expires or moves keys, so it runs when Redis is out of memory
-- (maxmemory with noeviction refuses every other function before it starts).
-- Returns: 1 dropped, 0 while the conversion is still running.
redis.register_function({
  function_name = "drop_stale_running",
  callback = function(KEYS, ARGV)
    if redis.call("HGET", KEYS[1], "status") == "in_progress" then
      return 0
    end
    redis.call("ZREM", KEYS[2], ARGV[1])
    return 1
  end,
  flags = { "allow-oom" },
})
