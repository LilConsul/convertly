-- Create a file batch and its items at once, then release as many held items as the owner has
-- free active slots: 1 created; 0 when a source file is gone, expired or another session's; -2
-- when the owner already has the limit of open (unfinished) batches. Nothing is written unless it
-- returns 1. The batch is counted among the owner's open batches and listed (`open_batch`), its
-- items stored held (`add_items`).
-- KEYS: named key tree in ARGV[1], including items, open batches and the release subtree
-- ARGV: named KEYS tree, owner, now, session TTL (ms), open-batches limit, batch JSON
--       {id, hash = {...}}, items' latest expires_at, new items JSON, ordered item ids JSON,
--       open batch ids JSON, release data JSON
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
