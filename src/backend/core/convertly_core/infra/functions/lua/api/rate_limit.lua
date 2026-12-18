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
