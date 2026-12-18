-- Release held items of one batch into the owner's free active slots (see `release_held`);
-- returns the number released. The scheduler's batches job runs it every tick.
-- KEYS: the named key tree in ARGV[1]
-- ARGV: named KEYS tree, release data JSON
-- Returns: the number of held conversions released.
redis.register_function({
  function_name = "release_held",
  callback = function(KEYS, ARGV)
    local k = named_keys(KEYS, ARGV[1])
    return release_held_with_keys(k, cjson.decode(ARGV[2]))
  end,
})
