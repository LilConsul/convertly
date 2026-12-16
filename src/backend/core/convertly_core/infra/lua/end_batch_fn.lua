-- A function other scripts embed: what every batch's end shares once its final status is stored
-- (`finish_batch.lua` in the scheduler, `end_unpack.lua`). The batch leaves `batches:open` and
-- stops pinning its zip (`pins_key`; for a batch without a zip, a set that never exists), emits
-- `done` to its stream and `batch_done` to the session's, and its hash and stream expire at
-- `expires_at`; the owner's batch index lives at least as long.
-- The MAXLEN placeholder is filled in from EVENTS_MAXLEN in scripts.py when the module loads.
local function end_batch(batch_key, events_key, open_key, owner_key, session_key, pins_key,
                         id, status, expires_at, session_ttl)
  redis.call('SREM', open_key, id)
  redis.call('SREM', pins_key, id)
  redis.call('XADD', events_key, 'MAXLEN', '~', {{EVENTS_MAXLEN}}, '*',
    'event', 'done', 'batch_id', id, 'status', status)
  redis.call('XADD', session_key, 'MAXLEN', '~', {{EVENTS_MAXLEN}}, '*',
    'event', 'batch_done', 'batch_id', id, 'status', status)
  redis.call('PEXPIRE', session_key, session_ttl)
  redis.call('PEXPIREAT', batch_key, expires_at)
  redis.call('PEXPIREAT', events_key, expires_at)
  -- GT never sets an expiry on a key without one, so the first end sets it plainly.
  if redis.call('PTTL', owner_key) < 0 then
    redis.call('PEXPIREAT', owner_key, expires_at)
  else
    redis.call('PEXPIREAT', owner_key, expires_at, 'GT')
  end
end
