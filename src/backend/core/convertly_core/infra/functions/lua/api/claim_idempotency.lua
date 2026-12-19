-- Claim an idempotency key: absent -> start it as ``processing`` with a short TTL, so a request
-- killed before it completes blocks retries only briefly.
-- Returns: {outcome, conv_id}: ``new``, ``reused`` (same key, another body), ``in_progress`` or
-- ``done`` (with the conversion id).
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): idem (idem:{owner}:{key}), body_hash, ttl (ms)
redis.register_function({
  function_name = "claim_idempotency",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local f = redis.call("HMGET", a.idem, "body_hash", "state", "conv_id")
    if not f[2] then
      -- A zero TTL means the upload expired. Only an existing submission can be replayed.
      if a.ttl == "0" then
        return { "new", "" }
      end
      redis.call("HSET", a.idem, "state", "processing", "body_hash", a.body_hash)
      redis.call("PEXPIRE", a.idem, a.ttl)
      return { "new", "" }
    end
    if f[1] ~= a.body_hash then
      return { "reused", "" }
    end
    if f[2] == "processing" then
      return { "in_progress", "" }
    end
    return { "done", f[3] or "" }
  end,
})
