-- Helpers for the event streams.

-- About how many entries each event stream keeps (trimmed with MAXLEN ~); equals
-- EVENTS_MAXLEN in convertly_core.infra.functions.events (a test checks it).
local EVENTS_MAXLEN = 1000

-- `append_event` appends `fields` (a flat field/value list) to one stream, trimmed to about
-- EVENTS_MAXLEN entries; the caller sets the stream's expiry.
local function append_event(stream, fields)
  return redis.call("XADD", stream, "MAXLEN", "~", EVENTS_MAXLEN, "*", unpack(fields))
end

-- `emit` appends a conversion's event to its stream and to its session's stream. The
-- conversion's stream lives until the conversion expires, the session's stream as long as the
-- session (`session_ttl_ms`). The event of a batch item carries `batch_id` (the conversion's
-- `batch` field), read with `expires_at` in one HMGET. An item a later batch reuses is already
-- succeeded and emits nothing more, so no event of that batch carries another batch's id.
local function emit(conv_key, conv_events, session_events, session_ttl_ms, fields)
  local conv = redis.call("HMGET", conv_key, "batch", "expires_at")
  if conv[1] then
    fields[#fields + 1] = "batch_id"
    fields[#fields + 1] = conv[1]
  end
  append_event(conv_events, fields)
  if conv[2] then
    redis.call("PEXPIREAT", conv_events, conv[2])
  end
  append_event(session_events, fields)
  redis.call("PEXPIRE", session_events, session_ttl_ms)
end
