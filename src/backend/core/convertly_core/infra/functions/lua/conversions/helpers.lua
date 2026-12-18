-- Helpers for conversions.

-- `is_active` is true for a conversion that is not finished yet: queued, held or running.
local function is_active(status)
  return status == "not_started" or status == "in_progress"
end

-- Whether `worker` holds the lease ('' skips the worker check, for the API and the scheduler).
local function holds(conv_key, worker)
  if redis.call("HGET", conv_key, "status") ~= "in_progress" then
    return false
  end
  return worker == "" or redis.call("HGET", conv_key, "worker") == worker
end

-- For the functions that queue a conversion (create_conversion, requeue, ...): put the session
-- on the round-robin list unless it is already there (each session once).
local function join_rotation(sessions_key, owner)
  if not redis.call("LPOS", sessions_key, owner) then
    redis.call("RPUSH", sessions_key, owner)
  end
end

-- `keep_listed` keeps a finished conversion in its owner's index as long as it lives. The id is
-- added back with its `created_at` (the index may have expired while the conversion queued or
-- ran), then the index lives at least until the conversion's new `expires_at`.
local function keep_listed(conv_key, index_key, conv_id, expires_at)
  redis.call("ZADD", index_key, redis.call("HGET", conv_key, "created_at"), conv_id)
  expire_not_before(index_key, expires_at)
end

-- For the functions that check the active-conversions limit (create_conversion, create_batch,
-- release_held): drop from the owner's active set the listed members whose conversion is gone
-- or finished, so a lost removal heals itself. A member added since the caller read the set is
-- new, so active, and is kept.
-- members: list of {key = conv:{member}, id = member}
local function prune_active(active, members)
  for _, member in ipairs(members) do
    if not is_active(redis.call("HGET", member.key, "status")) then
      redis.call("SREM", active, member.id)
    end
  end
end

-- `finalize` is what every finish of a conversion shares (succeed, finish, cancel): the hash
-- gets `status`, `expires_at` and the other `fields` (a flat field/value list, `finished_at`
-- among them) and loses `queue_position`; the source is unpinned; the conversion leaves
-- convs:running, its pending list (when `conv.pending` is given) and the owner's active set;
-- it expires at `expires_at` (set on the hash before emitting, since `emit` expires the event
-- stream from it), stays in the owner's index that long, and emits `done` with its status and
-- the `done` fields (a flat field/value list).
-- conv: {id, key = conv:{id}, pins = file:{source}:pins, running = convs:running,
--        pending = pending:{queue}:{owner} or nil, events = conv:{id}:events,
--        session_events = session:{owner}:events, index = convs:owner:{owner},
--        active = convs:active:{owner}}
local function finalize(conv, status, expires_at, session_ttl_ms, fields, done)
  redis.call("HSET", conv.key, "status", status, "expires_at", expires_at, unpack(fields))
  redis.call("HDEL", conv.key, "queue_position")
  redis.call("SREM", conv.pins, conv.id)
  redis.call("ZREM", conv.running, conv.id)
  if conv.pending then
    redis.call("LREM", conv.pending, 0, conv.id)
  end
  redis.call("SREM", conv.active, conv.id)
  redis.call("PEXPIREAT", conv.key, expires_at)
  keep_listed(conv.key, conv.index, conv.id, expires_at)
  local event = { "event", "done", "conversion_id", conv.id, "status", status }
  for _, value in ipairs(done) do
    event[#event + 1] = value
  end
  emit(conv.key, conv.events, conv.session_events, session_ttl_ms, event)
end

-- `conv_at` is the `finalize` conversion of `conv_id` from the 8 KEYS after KEYS[key_base], as
-- `finish_keys` (Python) lays them out: conv:{id}, file:{source}:pins, convs:running,
-- pending:{queue}:{owner}, conv:{id}:events, session:{owner}:events, convs:owner:{owner},
-- convs:active:{owner}.
local function conv_at(KEYS, key_base, conv_id)
  local k = key_base
  return {
    id = conv_id,
    key = KEYS[k + 1],
    pins = KEYS[k + 2],
    running = KEYS[k + 3],
    pending = KEYS[k + 4],
    events = KEYS[k + 5],
    session_events = KEYS[k + 6],
    index = KEYS[k + 7],
    active = KEYS[k + 8],
  }
end

-- For cancel and cancel_batch: cancel a conversion for its owner (codes of `CancelOutcome`,
-- Python). Queued or held (`not_started`): finalized at once as `cancelled` (`finalize`, no
-- errors); returns 1. Running: `cancel` is set for its worker to stop it (the worker reports
-- it, and takes it out of the active set, when it stops); returns 2. Finished: nothing
-- changes; returns -1. Gone: returns 0.
-- conv: as `finalize` takes it, from `conv_at`
local function cancel(conv, now, expires_at, session_ttl_ms)
  local status = redis.call("HGET", conv.key, "status")
  if not status then
    return 0
  end
  if status == "in_progress" then
    redis.call("HSET", conv.key, "cancel", 1)
    return 2
  end
  if status ~= "not_started" then
    return -1
  end
  finalize(conv, "cancelled", expires_at, session_ttl_ms, { "errors", "[]", "finished_at", now }, { "errors", "[]" })
  return 1
end
