-- Release held items of one batch into the owner's free active slots (see `release_held`);
-- returns the number released. The scheduler's batches job runs it every tick.
-- KEYS and ARGV: as `release_held_at` reads them, from the start.
redis.register_function{function_name = 'release_held', callback = function(KEYS, ARGV)
  return release_held_at(KEYS, ARGV, 0, 0)
end}
