-- A function the cancel scripts embed (CANCEL, the API's cancel_batch): cancel a conversion for
-- its owner. Queued or held (`not_started`): cancelled at once, its source unpinned, it taken
-- off its pending list and the owner's active set, expiring at the new `expires_at` (set before
-- emitting), kept in the owner's index that long, as FINISH does, and a `done` / `cancelled`
-- event; returns 'cancelled'. Running: `cancel` is set for its worker to stop it (the worker
-- reports it, and takes it out of the active set, when it stops); returns 'requested'.
-- Finished: nothing changes; returns its status ('' when the conversion is gone).
-- conv: {id, key = conv:{id}, pins = file:{source}:pins, running = convs:running,
--        pending = pending:{queue}:{owner}, events = conv:{id}:events,
--        session_events = session:{owner}:events, index = convs:owner:{owner},
--        active = convs:active:{owner}}
-- Runs after emit_fn.lua and keep_listed_fn.lua.
local function cancel(conv, now, expires_at, session_ttl_ms)
  local status = redis.call('HGET', conv.key, 'status')
  if not status then return '' end
  if status == 'in_progress' then
    redis.call('HSET', conv.key, 'cancel', 1)
    return 'requested'
  end
  if status ~= 'not_started' then return status end
  redis.call('HSET', conv.key, 'status', 'cancelled', 'errors', '[]', 'finished_at', now,
    'expires_at', expires_at)
  redis.call('HDEL', conv.key, 'queue_position', 'has_secrets', 'sealed_secrets')
  redis.call('SREM', conv.pins, conv.id)
  redis.call('ZREM', conv.running, conv.id)
  redis.call('LREM', conv.pending, 0, conv.id)
  redis.call('SREM', conv.active, conv.id)
  redis.call('PEXPIREAT', conv.key, expires_at)
  keep_listed(conv.key, conv.index, conv.id, expires_at)
  emit(conv.key, conv.events, conv.session_events, session_ttl_ms,
       {'event', 'done', 'conversion_id', conv.id, 'status', 'cancelled', 'errors', '[]'})
  return 'cancelled'
end

-- `cancel_at` runs `cancel` on the 8 KEYS after KEYS[key_base], as `cancel_args` (scripts.py)
-- lays them out: conv:{id}, file:{source}:pins, convs:running, pending:{queue}:{owner},
-- conv:{id}:events, session:{owner}:events, convs:owner:{owner}, convs:active:{owner}.
local function cancel_at(key_base, conv_id, now, expires_at, session_ttl_ms)
  local k = key_base
  return cancel({id = conv_id, key = KEYS[k + 1], pins = KEYS[k + 2], running = KEYS[k + 3],
                 pending = KEYS[k + 4], events = KEYS[k + 5], session_events = KEYS[k + 6],
                 index = KEYS[k + 7], active = KEYS[k + 8]}, now, expires_at, session_ttl_ms)
end
