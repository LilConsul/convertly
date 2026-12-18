-- Create a file batch and its items at once, then release as many held items as the owner has
-- free active slots: 1 created; 0 when a source file is gone, expired or another session's; -2
-- when the owner already has the limit of open (unfinished) batches. Nothing is written unless it
-- returns 1. The batch is counted among the owner's open batches and listed (`open_batch`), its
-- items stored held (`add_items`).
-- KEYS: the keys of the argument tree, in the order pack met them\n-- ARGV: one JSON argument tree (`args`): now, ttl (session TTL, ms), open_limit, batch
--       {id, hash}, batch_key, batches_open, batches_owner, batches_open_owner, open_batches
--       [{id, key}], items (see `add_items`) and release (see `release_held`)
-- Returns: 1 created, 0 for a gone source, -2 at the open-batches limit.
redis.register_function({
  function_name = "create_batch",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local now = tonumber(a.now)
    if not sources_live(a.items, now) then
      return 0
    end
    local open = { all = a.batches_open, owner = a.batches_open_owner, index = a.batches_owner, ttl = a.ttl }
    if
      not open_batch(
        open,
        a.open_batches,
        { id = a.batch.id, created_at = a.batch.hash.created_at },
        tonumber(a.open_limit)
      )
    then
      return -2
    end
    set_fields(a.batch_key, a.batch.hash)
    add_items(a.items)
    release_held(a.release)
    return 1
  end,
})
