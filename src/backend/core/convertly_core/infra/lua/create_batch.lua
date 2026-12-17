-- Create a file batch and its items at once, then release as many held items as the owner has
-- free active slots: 1 created; 0 when a source file is gone, expired or another session's; -2
-- when the owner already has the limit of open (unfinished) batches. Nothing is written unless it
-- returns 1. The batch is counted among the owner's open batches and listed (`open_batch`), its
-- items stored held (`add_items`).
-- KEYS: batch:{id}, batch:{id}:items, batch:{id}:held, batches:open, batches:owner:{owner},
--       convs:owner:{owner}, session:{owner}:events, batches:open:{owner},
--       then the items' KEYS (`add_items`: S sources, N new items),
--       then batch:{id} per listed open batch of the owner (M),
--       then the KEYS of `release_held_args` (scripts.py) for the first new items
-- ARGV: owner, now, session TTL (ms), the open-batches limit, the batch as a JSON object
--       {id, hash = {...}}, the items' latest expires_at, S, N, M, the batch's ordered item ids as
--       a JSON array, then the N items (`add_items`), the M open batch ids, then the ARGV of
--       `release_held_args`
-- Runs after emit_fn.lua, keep_listed_fn.lua, release_held_fn.lua, open_batch_fn.lua,
-- live_file_fn.lua and add_items_fn.lua (core).
local owner, now, ttl = ARGV[1], tonumber(ARGV[2]), ARGV[3]
local batch = cjson.decode(ARGV[5])
local items = {
  owner = owner, ttl = ttl, expires_at = ARGV[6], list = KEYS[2], held = KEYS[3],
  index = KEYS[6], session_events = KEYS[7], sources = tonumber(ARGV[7]),
  count = tonumber(ARGV[8]), key_base = 8, arg_base = 10,
}
local open_keys = items.key_base + 2 * (items.sources + items.count) -- KEYS before the open batches
local open_count = tonumber(ARGV[9])

if not sources_live(items, now) then return 0 end
local open = {all = KEYS[4], owner = KEYS[8], index = KEYS[5], ttl = ttl}
if not open_batch_at(open, batch, tonumber(ARGV[4]), open_keys, items.arg_base + items.count,
                     open_count) then
  return -2
end
for field, value in pairs(batch.hash) do redis.call('HSET', KEYS[1], field, value) end
add_items(items, cjson.decode(ARGV[10]))
release_held_at(open_keys + open_count, items.arg_base + items.count + open_count)
return 1
