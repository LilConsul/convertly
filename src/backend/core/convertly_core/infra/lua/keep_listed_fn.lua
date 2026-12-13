-- A function the finishing scripts (SUCCEED, FINISH, CANCEL) embed: keep a finished conversion
-- in its owner's index as long as it lives. The id is added back with its `created_at` (the
-- index may have expired while the conversion queued or ran), then the index's expiry is set
-- to the conversion's new `expires_at`: plainly when it has none (GT never sets a TTL on a key
-- without one), with GT otherwise, so it never shortens.
local function keep_listed(conv_key, index_key, conv_id, expires_at)
  redis.call('ZADD', index_key, redis.call('HGET', conv_key, 'created_at'), conv_id)
  if redis.call('PTTL', index_key) < 0 then
    redis.call('PEXPIREAT', index_key, expires_at)
  else
    redis.call('PEXPIREAT', index_key, expires_at, 'GT')
  end
end
