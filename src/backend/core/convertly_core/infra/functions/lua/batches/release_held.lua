-- Release held items of one batch into the owner's free active slots (see `release_held`);
-- returns the number released. The scheduler's batches job runs it every tick.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`) with a `release` subtree (see `release_held`)
-- Returns: the number of held conversions released.
redis.register_function({
  function_name = "release_held",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    return release_held(a.release)
  end,
})
