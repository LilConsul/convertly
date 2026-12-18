-- Store a zip batch `unpacking`, with no items yet, and keep its zip until the worker is done
-- with it: 1 stored; 0 when the zip is gone, expired or another session's; -2 when the owner
-- already has the limit of open (unfinished) batches. Nothing is written unless it returns 1.
-- The batch counts among the owner's open batches from now (`open_batch`), and lists itself in
-- file:{zip}:unpacking, which keeps the zip (RELEASE_FILE refuses while it has a member).
-- KEYS: the keys of the argument tree, in the order pack met them\n-- ARGV: one JSON argument tree (`args`): owner, now, ttl (session TTL, ms), open_limit, batch
--       {id, hash}, batch_key, batches_open, batches_owner, batches_open_owner, zip,
--       zip_unpacking, open_batches [{id, key}]
-- Returns: 1 stored, 0 for a gone zip, -2 at the open-batches limit.
redis.register_function({
  function_name = "store_unpacking",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local now = tonumber(a.now)
    if not live_file(a.zip, a.owner, now) then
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
    redis.call("SADD", a.zip_unpacking, a.batch.id)
    return 1
  end,
})
