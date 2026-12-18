-- Store a zip batch `unpacking`, with no items yet, and keep its zip until the worker is done
-- with it: 1 stored; 0 when the zip is gone, expired or another session's; -2 when the owner
-- already has the limit of open (unfinished) batches. Nothing is written unless it returns 1.
-- The batch counts among the owner's open batches from now (`open_batch`), and lists itself in
-- file:{zip}:unpacking, which keeps the zip (RELEASE_FILE refuses while it has a member).
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): owner, now, batch {id, hash}, batch_key, open (see
--       `open_batch`), zip, zip_unpacking
-- Returns: 1 stored, 0 for a gone zip, -2 at the open-batches limit.
redis.register_function({
  function_name = "store_unpacking",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local now = tonumber(a.now)
    if not live_file(a.zip, a.owner, now) then
      return 0
    end
    if not open_batch(a.open, a.batch) then
      return -2
    end
    set_fields(a.batch_key, a.batch.hash)
    redis.call("SADD", a.zip_unpacking, a.batch.id)
    count(a.metrics, "created|zip")
    return 1
  end,
})
