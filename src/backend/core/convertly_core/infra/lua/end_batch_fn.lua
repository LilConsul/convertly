-- A function other scripts embed: what every batch's end shares once its final status is stored
-- (`finish_batch.lua` in the scheduler, `end_unpack.lua`). The batch leaves `batches:open` and
-- its owner's open batches and stops pinning its zip (`pins`; for a batch without a zip, a set
-- that never exists), emits `done` to its stream and `batch_done` to the session's, and its hash
-- and stream expire at `expires_at`; the owner's batch index lives at least as long.
-- batch: {id, key = batch:{id}, events = batch:{id}:events, open = batches:open,
--         open_owner = batches:open:{owner}, index = batches:owner:{owner},
--         session_events = session:{owner}:events, pins = file:{zip}:pins}
-- Runs after emit_fn.lua and keep_listed_fn.lua.
local function end_batch(batch, status, expires_at, session_ttl_ms)
  redis.call('SREM', batch.open, batch.id)
  redis.call('SREM', batch.open_owner, batch.id)
  redis.call('SREM', batch.pins, batch.id)
  append_event(batch.events, {'event', 'done', 'batch_id', batch.id, 'status', status})
  append_event(batch.session_events,
               {'event', 'batch_done', 'batch_id', batch.id, 'status', status})
  redis.call('PEXPIRE', batch.session_events, session_ttl_ms)
  redis.call('PEXPIREAT', batch.key, expires_at)
  redis.call('PEXPIREAT', batch.events, expires_at)
  expire_not_before(batch.index, expires_at)
end
