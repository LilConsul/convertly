#!lua name=convertly_scheduler

-- The convertly_scheduler library: the scheduler's own functions (convertly_scheduler.functions
-- names each one). Only the scheduler calls them and they use no shared helper, so they live
-- here, not in convertly_state. Every function documents its KEYS, ARGV and return value; keep
-- each compatible within a release (add ARGV only at the end), an incompatible change takes a
-- new function name.
-- Under maxmemory with noeviction, Redis refuses an FCALL of a function without `allow-oom`
-- before it runs. The functions that only delete, expire or move keys carry it, so the
-- scheduler keeps its lock and the cleanup that frees memory still runs.

-- PEXPIRE only if the lock still belongs to the caller (KEYS[1] lock, ARGV[1] holder, ARGV[2] ttl).
redis.register_function{function_name = 'renew_lock', callback = function(KEYS, ARGV)
  if redis.call('GET', KEYS[1]) == ARGV[1] then
      return redis.call('PEXPIRE', KEYS[1], ARGV[2])
  end
  return 0
end, flags = {'allow-oom'}}

-- DEL only if the lock still belongs to the caller (KEYS[1] lock, ARGV[1] holder).
redis.register_function{function_name = 'release_lock', callback = function(KEYS, ARGV)
  if redis.call('GET', KEYS[1]) == ARGV[1] then
      return redis.call('DEL', KEYS[1])
  end
  return 0
end, flags = {'allow-oom'}}

-- Record that the unpack task of a zip batch was queued, while the batch is still unpacking and
-- not yet marked; a batch that moved on (unpacked, cancelled, failed) is left untouched.
-- KEYS: batch:{id}
-- ARGV: now (ms)
redis.register_function{function_name = 'mark_kicked', callback = function(KEYS, ARGV)
  if redis.call('HGET', KEYS[1], 'status') ~= 'unpacking' then return 0 end
  if redis.call('HEXISTS', KEYS[1], 'kicked_at') == 1 then return 0 end
  redis.call('HSET', KEYS[1], 'kicked_at', ARGV[1])
  return 1
end}

-- After the scheduler kicked (or skipped) the head of a session's pending list: pop it, unless
-- the head changed meanwhile (a retry went to the front), then move the session to the back of
-- the round-robin list, or drop it from the list when it has nothing left. Peek, kick, then
-- advance: a scheduler that dies before this kicks the same attempt again, which START skips.
-- KEYS: pending:{queue}:sessions, pending:{queue}:{owner}   ARGV: owner, conv id ('' for none)
redis.register_function{function_name = 'advance', callback = function(KEYS, ARGV)
  if ARGV[2] ~= '' and redis.call('LINDEX', KEYS[2], 0) == ARGV[2] then
    redis.call('LPOP', KEYS[2])
  end
  if redis.call('LLEN', KEYS[2]) == 0 then
    redis.call('LREM', KEYS[1], 0, ARGV[1])
  elseif redis.call('LINDEX', KEYS[1], 0) == ARGV[1] then
    redis.call('LMOVE', KEYS[1], KEYS[1], 'LEFT', 'RIGHT')
  end
  return 1
end, flags = {'allow-oom'}}

-- Claim a blob for deletion from disk: 1 claimed (its blob:{sha} and orphan entry are gone, the
-- caller deletes the bytes next), 0 still in use or not due. With a cutoff (the orphan sweep) the
-- blob must have refs <= 0 and have been orphaned at or before the cutoff; a blob back in use is
-- taken off blobs:orphan. Without one ('', reconciliation of a file Redis does not know) it is
-- claimed only while no blob:{sha} exists. An upload of the same content (TAKE_FILE) in between
-- raises refs and removes the orphan entry, so it rescues the blob.
-- KEYS: blob:{sha}, blobs:orphan   ARGV: sha256, cutoff (epoch ms) or ''
redis.register_function{function_name = 'claim_orphan', callback = function(KEYS, ARGV)
  if ARGV[2] == '' then
    if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
    redis.call('ZREM', KEYS[2], ARGV[1])
    return 1
  end
  local refs = tonumber(redis.call('HGET', KEYS[1], 'refs') or '0')
  if refs > 0 then
    redis.call('ZREM', KEYS[2], ARGV[1])
    return 0
  end
  local score = redis.call('ZSCORE', KEYS[2], ARGV[1])
  if not score or tonumber(score) > tonumber(ARGV[2]) then return 0 end
  redis.call('DEL', KEYS[1])
  redis.call('ZREM', KEYS[2], ARGV[1])
  return 1
end, flags = {'allow-oom'}}

-- Drop a convs:running entry whose conversion is not running (finished, requeued or gone):
-- 1 dropped, 0 kept. Checked here, not by the caller, so a START in between keeps its entry.
-- KEYS: conv:{id}, convs:running   ARGV: conv id
redis.register_function{function_name = 'drop_stale_running', callback = function(KEYS, ARGV)
  if redis.call('HGET', KEYS[1], 'status') == 'in_progress' then return 0 end
  redis.call('ZREM', KEYS[2], ARGV[1])
  return 1
end, flags = {'allow-oom'}}
