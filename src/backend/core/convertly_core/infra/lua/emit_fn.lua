-- A function the scripts that emit an event embed: append `fields` (a flat field/value list)
-- to the conversion's stream and to its session's stream. The conversion's stream lives until the
-- conversion expires, the session's stream as long as the session (`session_ttl_ms`).
-- The event of a batch item carries `batch_id` (the conversion's `batch` field).
-- The MAXLEN placeholder is filled in from EVENTS_MAXLEN in scripts.py when the module loads.
local function emit(conv_key, conv_events, session_events, session_ttl_ms, fields)
  local batch = redis.call('HGET', conv_key, 'batch')
  if batch then
    fields[#fields + 1] = 'batch_id'
    fields[#fields + 1] = batch
  end
  redis.call('XADD', conv_events, 'MAXLEN', '~', {{EVENTS_MAXLEN}}, '*', unpack(fields))
  local expires_at = redis.call('HGET', conv_key, 'expires_at')
  if expires_at then redis.call('PEXPIREAT', conv_events, expires_at) end
  redis.call('XADD', session_events, 'MAXLEN', '~', {{EVENTS_MAXLEN}}, '*', unpack(fields))
  redis.call('PEXPIRE', session_events, session_ttl_ms)
end
