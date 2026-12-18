-- Drop a convs:running entry whose conversion is not running (finished, requeued or gone):
-- 1 dropped, 0 kept. Checked here, not by the caller, so a START in between keeps its entry.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): conv {id, key}, running (convs:running)
-- allow-oom: it only deletes, expires or moves keys, so it runs when Redis is out of memory
-- (maxmemory with noeviction refuses every other function before it starts).
-- Returns: 1 dropped, 0 while the conversion is still running.
redis.register_function({
  function_name = "drop_stale_running",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    if redis.call("HGET", a.conv.key, "status") == "in_progress" then
      return 0
    end
    redis.call("ZREM", a.running, a.conv.id)
    return 1
  end,
  flags = { "allow-oom" },
})
