-- Create the items of a zip batch the worker unpacked and store what it found (the batch hash
-- it passes overwrites the stored fields: `in_progress`, the skipped pairs, ...), then release
-- as many held items as the owner has free active slots: 1 created; 0 when a file taken from
-- the zip is gone, expired or another session's; 2 when the batch is no longer `unpacking`
-- (another delivery won it, or it was cancelled or failed meanwhile). Nothing is written unless
-- it returns 1. The batch counts among the open batches since the API stored it, so no limit is
-- checked; it leaves file:{zip}:unpacking, since its items pin their own files.
-- KEYS: batch:{id}, batch:{id}:items, batch:{id}:held, convs:owner:{owner},
--       session:{owner}:events, file:{zip}:unpacking,
--       then the items' KEYS (`add_items`: S sources, N new items),
--       then the KEYS of `release_held_args` (Python) for the first new items
-- ARGV: owner, now, session TTL (ms), the batch as a JSON object {id, hash = {...}}, the items'
--       latest expires_at, S, N, the batch's ordered item ids as a JSON array, then the N items
--       (`add_items`), then the ARGV of `release_held_args`
-- Returns: 1 created, 0 when a source is unavailable, 2 when the batch is no longer unpacking.
redis.register_function({
  function_name = "create_unpacked",
  callback = function(KEYS, ARGV)
    local owner, now, ttl = ARGV[1], tonumber(ARGV[2]), ARGV[3]
    local batch = cjson.decode(ARGV[4])
    local items = {
      owner = owner,
      ttl = ttl,
      expires_at = ARGV[5],
      list = KEYS[2],
      held = KEYS[3],
      index = KEYS[4],
      session_events = KEYS[5],
      sources = tonumber(ARGV[6]),
      count = tonumber(ARGV[7]),
      key_base = 6,
      arg_base = 8,
    }

    if redis.call("HGET", KEYS[1], "status") ~= "unpacking" then
      return 2
    end
    if not sources_live(KEYS, items, now) then
      return 0
    end
    set_fields(KEYS[1], batch.hash)
    add_items(KEYS, ARGV, items, cjson.decode(ARGV[8]))
    redis.call("SREM", KEYS[6], batch.id)
    release_held_at(KEYS, ARGV, items.key_base + 2 * (items.sources + items.count), items.arg_base + items.count)
    return 1
  end,
})
