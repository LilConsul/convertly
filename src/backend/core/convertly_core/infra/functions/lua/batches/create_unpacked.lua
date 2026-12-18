-- Create the items of a zip batch the worker unpacked and store what it found (the batch hash
-- it passes overwrites the stored fields: `in_progress`, the skipped pairs, ...), then release
-- as many held items as the owner has free active slots: 1 created; 0 when a file taken from
-- the zip is gone, expired or another session's; 2 when the batch is no longer `unpacking`
-- (another delivery won it, or it was cancelled or failed meanwhile). Nothing is written unless
-- it returns 1. The batch counts among the open batches since the API stored it, so no limit is
-- checked; it leaves file:{zip}:unpacking, since its items pin their own files.
-- KEYS: named key tree in ARGV[1], including items and the release subtree
-- ARGV: named KEYS tree, owner, now, session TTL (ms), batch JSON {id, hash = {...}}, items'
--       latest expires_at, new items JSON, ordered item ids JSON, release data JSON
-- Returns: 1 created, 0 for a gone source, 2 when the batch is no longer unpacking.
redis.register_function({
  function_name = "create_unpacked",
  callback = function(KEYS, ARGV)
    local k = named_keys(KEYS, ARGV[1])
    local owner, now, ttl = ARGV[2], tonumber(ARGV[3]), ARGV[4]
    local batch = cjson.decode(ARGV[5])
    local new_items = cjson.decode(ARGV[7])
    local order = cjson.decode(ARGV[8])
    local items = {
      owner = owner,
      ttl = ttl,
      expires_at = ARGV[6],
      list = k.batch_items,
      held = k.held,
      index = k.convs_owner,
      session_events = k.session_events,
      sources = k.items.sources,
      conversions = k.items.conversions,
    }

    if redis.call("HGET", k.batch, "status") ~= "unpacking" then
      return 2
    end
    if not sources_live(items, now) then
      return 0
    end
    set_fields(k.batch, batch.hash)
    add_items(items, new_items, order)
    redis.call("SREM", k.zip_unpacking, batch.id)
    release_held_with_keys(k.release, cjson.decode(ARGV[9]))
    return 1
  end,
})
