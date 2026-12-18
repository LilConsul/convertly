-- Store a zip batch `unpacking`, with no items yet, and keep its zip until the worker is done
-- with it: 1 stored; 0 when the zip is gone, expired or another session's; -2 when the owner
-- already has the limit of open (unfinished) batches. Nothing is written unless it returns 1.
-- The batch counts among the owner's open batches from now (`open_batch`), and lists itself in
-- file:{zip}:unpacking, which keeps the zip (RELEASE_FILE refuses while it has a member).
-- KEYS: batch:{id}, batches:open, batches:owner:{owner}, batches:open:{owner}, file:{zip},
--       file:{zip}:unpacking, then batch:{id} per listed open batch of the owner (M)
-- ARGV: owner, now, session TTL (ms), the open-batches limit, the batch as a JSON object
--       {id, hash = {...}}, M, then the M open batch ids
-- Returns: 1 stored, 0 when the zip is unavailable, -2 at the open-batch limit.
redis.register_function({
  function_name = "store_unpacking",
  callback = function(KEYS, ARGV)
    local owner, now, ttl = ARGV[1], tonumber(ARGV[2]), ARGV[3]
    local batch = cjson.decode(ARGV[5])

    if not live_file(KEYS[5], owner, now) then
      return 0
    end
    local open = { all = KEYS[2], owner = KEYS[4], index = KEYS[3], ttl = ttl }
    if not open_batch_at(KEYS, ARGV, open, batch, tonumber(ARGV[4]), 6, 6, tonumber(ARGV[6])) then
      return -2
    end
    set_fields(KEYS[1], batch.hash)
    redis.call("SADD", KEYS[6], batch.id)
    return 1
  end,
})
