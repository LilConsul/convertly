#!lua name=convertly_api

-- The convertly_api library: the API's own functions (convertly_api.functions names each one).
-- Only the API calls them and they use no shared helper, so they live here, not in
-- convertly_state. Every function documents its KEYS, ARGV and return value; keep each
-- compatible within a release (add ARGV only at the end), an incompatible change takes a new
-- function name.

-- Renew a session if it exists: 1 when renewed, 0 when it is gone.
redis.register_function{function_name = 'touch', callback = function(KEYS, ARGV)
  if redis.call('EXISTS', KEYS[1]) == 0 then return 0 end
  redis.call('HSET', KEYS[1], 'last_seen', ARGV[1])
  redis.call('PEXPIRE', KEYS[1], ARGV[2])
  return 1
end}

-- Count one request against every bucket, in one round trip: INCR each counter, and give a new
-- one the TTL that ends with its window.
-- Returns {count, pttl, count, pttl, ...} in the order of KEYS; the caller compares the counts
-- with the limits.
-- KEYS: ratelimit:{scope}:{id}:{bucket}:{window}, ...   ARGV: ms until the window ends
redis.register_function{function_name = 'rate_limit', callback = function(KEYS, ARGV)
  local result = {}
  for _, key in ipairs(KEYS) do
    local count = redis.call('INCR', key)
    if count == 1 then
      redis.call('PEXPIRE', key, ARGV[1])
    end
    result[#result + 1] = count
    result[#result + 1] = redis.call('PTTL', key)
  end
  return result
end}

-- Claim an idempotency key: absent -> start it as ``processing`` with a short TTL, so a request
-- killed before it completes blocks retries only briefly.
-- Returns {outcome, conv_id}: ``new``, ``reused`` (same key, another body), ``in_progress`` or
-- ``done`` (with the conversion id).
-- KEYS: idem:{owner}:{key}   ARGV: body hash, ttl in ms
redis.register_function{function_name = 'claim_idempotency', callback = function(KEYS, ARGV)
  local f = redis.call('HMGET', KEYS[1], 'body_hash', 'state', 'conv_id')
  if not f[2] then
    redis.call('HSET', KEYS[1], 'state', 'processing', 'body_hash', ARGV[1])
    redis.call('PEXPIRE', KEYS[1], ARGV[2])
    return {'new', ''}
  end
  if f[1] ~= ARGV[1] then return {'reused', ''} end
  if f[2] == 'processing' then return {'in_progress', ''} end
  return {'done', f[3] or ''}
end}

-- Mark a claimed key ``done`` with its conversion and give it its full TTL; a key that already
-- expired stays gone. KEYS: idem:{owner}:{key}   ARGV: conversion id, ttl in ms
redis.register_function{function_name = 'complete_idempotency', callback = function(KEYS, ARGV)
  if redis.call('EXISTS', KEYS[1]) == 0 then return 0 end
  redis.call('HSET', KEYS[1], 'state', 'done', 'conv_id', ARGV[1])
  redis.call('PEXPIRE', KEYS[1], ARGV[2])
  return 1
end}
