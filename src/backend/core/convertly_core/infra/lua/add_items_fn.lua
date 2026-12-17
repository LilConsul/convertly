-- Functions the scripts that create a batch's items embed (create_batch.lua for a file batch,
-- create_unpacked.lua for a zip batch's). Both lay out the items' KEYS from KEYS[key_base + 1]:
-- file:{id} and file:{id}:pins per source (S of them), then conv:{id} and conv:{id}:events per
-- new item (N); and their ARGV from ARGV[arg_base + 1]: the N items, each a JSON object
-- {id, hash = {...}, source = <index of its source, 1-based>}.
-- `sources_live` is true when every source is the owner's and unexpired at `now`.
-- `add_items` stores every new item as a `not_started` conversion with stage `held`: its source
-- is pinned, it joins the owner's index (kept at least until `expires_at`, the items' latest)
-- and the batch's held list and gets a `progress` / `held` event. Then the batch's items list
-- gets every id of `order` (reused items, an earlier succeeded conversion, only take their place
-- there).
-- items: {owner, ttl, expires_at, list = batch:{id}:items, held = batch:{id}:held,
--         index = convs:owner:{owner}, session_events = session:{owner}:events,
--         sources = S, count = N, key_base, arg_base}
-- Runs after emit_fn.lua, keep_listed_fn.lua and live_file_fn.lua.
local function sources_live(items, now)
  for index = 1, items.sources do
    if not live_file(KEYS[items.key_base + 2 * index - 1], items.owner, now) then return false end
  end
  return true
end

local function add_items(items, order)
  local item_keys = items.key_base + 2 * items.sources
  for index = 1, items.count do
    local item = cjson.decode(ARGV[items.arg_base + index])
    local conv, events = KEYS[item_keys + 2 * index - 1], KEYS[item_keys + 2 * index]
    for field, value in pairs(item.hash) do redis.call('HSET', conv, field, value) end
    redis.call('SADD', KEYS[items.key_base + 2 * item.source], item.id)
    redis.call('ZADD', items.index, item.hash.created_at, item.id)
    redis.call('RPUSH', items.held, item.id)
    emit(conv, events, items.session_events, items.ttl,
         {'event', 'progress', 'conversion_id', item.id, 'stage', 'held'})
  end
  if items.count > 0 then expire_not_before(items.index, items.expires_at) end
  for _, item_id in ipairs(order) do redis.call('RPUSH', items.list, item_id) end
end
