-- Claim an idempotency key: absent -> start it as ``processing`` with a short TTL, so a request
-- killed before it completes blocks retries only briefly.
-- Returns: {outcome, conv_id}: ``new``, ``reused`` (same key, another body), ``in_progress`` or
-- ``done`` (with the conversion id).
-- KEYS: idem:{owner}:{key}   ARGV: body hash, ttl in ms
redis.register_function({
  function_name = "claim_idempotency",
  callback = function(KEYS, ARGV)
    local f = redis.call("HMGET", KEYS[1], "body_hash", "state", "conv_id")
    if not f[2] then
      redis.call("HSET", KEYS[1], "state", "processing", "body_hash", ARGV[1])
      redis.call("PEXPIRE", KEYS[1], ARGV[2])
      return { "new", "" }
    end
    if f[1] ~= ARGV[1] then
      return { "reused", "" }
    end
    if f[2] == "processing" then
      return { "in_progress", "" }
    end
    return { "done", f[3] or "" }
  end,
})
