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
    local k = named_keys(KEYS, ARGV[1])
    local owner, now, ttl = ARGV[2], tonumber(ARGV[3]), ARGV[4]
    local batch = cjson.decode(ARGV[6])
    local new_items = cjson.decode(ARGV[8])
    local order = cjson.decode(ARGV[9])
    local open_ids = cjson.decode(ARGV[10])
    local items = {
      owner = owner,
      ttl = ttl,
      expires_at = ARGV[7],
      list = k.batch_items,
      held = k.held,
      index = k.convs_owner,
      session_events = k.session_events,
      sources = k.items.sources,
      conversions = k.items.conversions,
    }

    if not sources_live(items, now) then
      return 0
    end
    local open = { all = k.batches_open, owner = k.batches_open_owner, index = k.batches_owner, ttl = ttl }
    local listed = {}
    for index, batch_key in ipairs(k.open_batches) do
      listed[index] = { key = batch_key.key, id = open_ids[index] }
    end
    if not open_batch(open, listed, { id = batch.id, created_at = batch.hash.created_at }, tonumber(ARGV[5])) then
      return -2
    end
    set_fields(k.batch, batch.hash)
    add_items(items, new_items, order)
    release_held_with_keys(k.release, cjson.decode(ARGV[11]))
    return 1
  end,
})
