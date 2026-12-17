-- Release held items of one batch into the owner's free active slots (see release_held_fn.lua);
-- returns the number released. The scheduler's batches job runs it every tick.
-- KEYS and ARGV: as `release_held_at` reads them (release_held_fn.lua), from the start.
-- Runs after join_rotation_fn.lua, emit_fn.lua, prune_active_fn.lua and release_held_fn.lua.
return release_held_at(0, 0)
