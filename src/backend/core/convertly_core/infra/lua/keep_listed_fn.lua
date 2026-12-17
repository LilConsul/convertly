-- Functions for keys that must live at least until a time: an owner's index, a batch's keys.
-- `expire_not_before` sets `key` to expire at `at` (epoch ms) unless it already lives longer:
-- plainly when it has no expiry (GT never sets a TTL on a key without one), with GT otherwise,
-- so it never shortens.
local function expire_not_before(key, at)
  if redis.call('PTTL', key) < 0 then
    redis.call('PEXPIREAT', key, at)
  else
    redis.call('PEXPIREAT', key, at, 'GT')
  end
end

-- `keep_listed`, which the finishing scripts (SUCCEED, FINISH, CANCEL) embed, keeps a finished
-- conversion in its owner's index as long as it lives. The id is added back with its
-- `created_at` (the index may have expired while the conversion queued or ran), then the
-- index lives at least until the conversion's new `expires_at`.
local function keep_listed(conv_key, index_key, conv_id, expires_at)
  redis.call('ZADD', index_key, redis.call('HGET', conv_key, 'created_at'), conv_id)
  expire_not_before(index_key, expires_at)
end
