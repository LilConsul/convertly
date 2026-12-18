-- Store a zip batch `unpacking`, with no items yet, and keep its zip until the worker is done
-- with it: 1 stored; 0 when the zip is gone, expired or another session's; -2 when the owner
-- already has the limit of open (unfinished) batches. Nothing is written unless it returns 1.
-- The batch counts among the owner's open batches from now (`open_batch`), and lists itself in
-- file:{zip}:unpacking, which keeps the zip (RELEASE_FILE refuses while it has a member).
-- KEYS: named key tree in ARGV[1], including listed open batches
-- ARGV: named KEYS tree, owner, now, session TTL (ms), open-batches limit, batch JSON,
--       open batch ids JSON
-- Returns: 1 stored, 0 for a gone zip, -2 at the open-batches limit.
redis.register_function({
  function_name = "store_unpacking",
  callback = function(KEYS, ARGV)
    local k = named_keys(KEYS, ARGV[1])
    local owner, now, ttl = ARGV[2], tonumber(ARGV[3]), ARGV[4]
    local batch = cjson.decode(ARGV[6])
    local open_ids = cjson.decode(ARGV[7])

    if not live_file(k.zip, owner, now) then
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
    redis.call("SADD", k.zip_unpacking, batch.id)
    return 1
  end,
})
