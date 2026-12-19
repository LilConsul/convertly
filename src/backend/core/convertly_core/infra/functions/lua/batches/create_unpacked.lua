-- Create the items of a zip batch the worker unpacked and store what it found (the batch hash
-- it passes overwrites the stored fields: `in_progress`, the skipped pairs, ...), then release
-- as many held items as the owner has free active slots: 1 created; 0 when a file taken from
-- the zip is gone, expired or another session's; 2 when the batch is no longer `unpacking`
-- (another delivery won it, or it was cancelled or failed meanwhile). Nothing is written unless
-- it returns 1. The batch counts among the open batches since the API stored it, so no limit is
-- checked; it leaves file:{zip}:unpacking, since its items pin their own files.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): now, batch {id, hash}, batch_key, zip_unpacking, items
--       (see `add_items`) and release (see `release_held`)
-- Returns: 1 created, 0 for a gone source, 2 when the batch is no longer unpacking.
redis.register_function({
  function_name = "create_unpacked",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local now = tonumber(a.now)
    if redis.call("HGET", a.batch_key, "status") ~= "unpacking" then
      return 2
    end
    if not sources_live(a.items, now) then
      return 0
    end
    set_fields(a.batch_key, a.batch.hash)
    redis.call("HDEL", a.batch_key, "sealed_secrets")
    add_items(a.items)
    redis.call("SREM", a.zip_unpacking, a.batch.id)
    release_held(a.release)
    return 1
  end,
})
