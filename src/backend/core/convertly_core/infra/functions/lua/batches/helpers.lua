-- Helpers for batches and their items.

-- For the functions that release held batch items (create_batch, create_unpacked,
-- release_held).
-- `release_held` moves items from the head of `batch:{id}:held` into their queue, as many as
-- the owner has free active slots (`limit` minus the active set's size, after
-- `prune_active`). `candidates` are the head of the held list as the caller read it, in order;
-- each one is released only while it is still the head, so two releases never queue it twice.
-- A head whose conversion is gone or no longer `not_started` / `held` (cancelled or timed out
-- meanwhile) is just popped. Releasing: stage `queued` and `queued_at` = now, into the active
-- set, to the back of its pending list, the session onto the rotation, a `progress` / `queued`
-- event; the batch's `released_at` becomes now. Returns the number released.
-- held: {owner, active = convs:active:{owner}, list = batch:{id}:held,
--        session_events = session:{owner}:events, batch = batch:{id}, limit, ttl, now}
-- members: list of {key = conv:{member}, id = member}
-- candidates: list of {id, conv, events, pending, sessions}
local function release_held(held, members, candidates)
  prune_active(held.active, members)
  local free = tonumber(held.limit) - redis.call("SCARD", held.active)
  local released = 0
  for _, candidate in ipairs(candidates) do
    if free <= 0 or redis.call("LINDEX", held.list, 0) ~= candidate.id then
      break
    end
    redis.call("LPOP", held.list)
    local conv = redis.call("HMGET", candidate.conv, "status", "stage")
    if conv[1] == "not_started" and conv[2] == "held" then
      redis.call("HSET", candidate.conv, "stage", "queued", "queued_at", held.now)
      redis.call("SADD", held.active, candidate.id)
      redis.call("PEXPIRE", held.active, held.ttl)
      redis.call("RPUSH", candidate.pending, candidate.id)
      join_rotation(candidate.sessions, held.owner)
      emit(
        candidate.conv,
        candidate.events,
        held.session_events,
        held.ttl,
        { "event", "progress", "conversion_id", candidate.id, "stage", "queued" }
      )
      released = released + 1
      free = free - 1
    end
  end
  if released > 0 then
    redis.call("HSET", held.batch, "released_at", held.now)
  end
  return released
end

-- Resolve a named release key subtree and its data object before calling `release_held`.
local function release_held_with_keys(k, data)
  local members = {}
  for index, key in ipairs(k.members) do
    members[index] = { key = key, id = data.members[index] }
  end
  local candidates = {}
  for index, candidate_keys in ipairs(k.candidates) do
    candidates[index] = {
      id = data.candidates[index],
      conv = candidate_keys.conv,
      events = candidate_keys.events,
      pending = candidate_keys.pending,
      sessions = candidate_keys.sessions,
    }
  end
  return release_held({
    owner = data.owner,
    limit = data.limit,
    ttl = data.ttl,
    now = data.now,
    active = k.active,
    list = k.held,
    session_events = k.session_events,
    batch = k.batch,
  }, members, candidates)
end

-- For the functions that store a new batch (create_batch, store_unpacking): count it among its
-- owner's open (unfinished) batches and list it in the owner's index.
-- `open_batch` first drops the listed open batches that are gone or final, so a batch whose
-- finish was lost never blocks the session; then refuses (returns false, nothing written) once
-- the owner has `limit` open batches. Otherwise the batch joins `batches:open` and
-- `batches:open:{owner}` (which lives as long as the session) and `batches:owner:{owner}`, and
-- it returns true. An open batch must stay listed: a TTL an earlier batch's finish left on the
-- index is removed (the scheduler keeps it removed while any batch of the owner is open, and
-- sets it again at the end).
-- open: {all = batches:open, owner = batches:open:{owner}, index = batches:owner:{owner},
--        ttl = session TTL (ms)}
-- listed: list of {key = batch:{id}, id} per open batch of the owner, as the caller read them
-- batch: {id, created_at}
local function open_batch(open, listed, batch, limit)
  for _, other in ipairs(listed) do
    local status = redis.call("HGET", other.key, "status")
    if status ~= "unpacking" and status ~= "in_progress" then
      redis.call("SREM", open.owner, other.id)
    end
  end
  if redis.call("SCARD", open.owner) >= limit then
    return false
  end
  redis.call("SADD", open.all, batch.id)
  redis.call("SADD", open.owner, batch.id)
  redis.call("PEXPIRE", open.owner, open.ttl)
  redis.call("ZADD", open.index, batch.created_at, batch.id)
  redis.call("PERSIST", open.index)
  return true
end

-- For the functions that create a batch's items (create_batch for a file batch,
-- create_unpacked for a zip batch's). `sources_live` is true when every source is the owner's
-- and unexpired at `now`.
-- `add_items` stores every new item as a `not_started` conversion with stage `held`: its source
-- is pinned, it joins the owner's index (kept at least until `expires_at`, the items' latest)
-- and the batch's held list and gets a `progress` / `held` event. Then the batch's items list
-- gets every id of `order` (reused items, an earlier succeeded conversion, only take their place
-- there).
-- items: {owner, ttl, expires_at, list = batch:{id}:items, held = batch:{id}:held,
--         index = convs:owner:{owner}, session_events = session:{owner}:events,
--         sources = [{file, pins}], conversions = [{key, events}]}
local function sources_live(items, now)
  for _, source in ipairs(items.sources) do
    if not live_file(source.file, items.owner, now) then
      return false
    end
  end
  return true
end

local function add_items(items, new_items, order)
  for index, item in ipairs(new_items) do
    local conv = items.conversions[index]
    local source = items.sources[item.source]
    set_fields(conv.key, item.hash)
    redis.call("SADD", source.pins, item.id)
    redis.call("ZADD", items.index, item.hash.created_at, item.id)
    redis.call("RPUSH", items.held, item.id)
    emit(
      conv.key,
      conv.events,
      items.session_events,
      items.ttl,
      { "event", "progress", "conversion_id", item.id, "stage", "held" }
    )
  end
  if #new_items > 0 then
    expire_not_before(items.index, items.expires_at)
  end
  for _, item_id in ipairs(order) do
    redis.call("RPUSH", items.list, item_id)
  end
end

-- What every batch's end shares once its final status is stored (finish_batch, end_unpack).
-- The batch leaves `batches:open` and its owner's open batches, emits `done` to its stream and
-- `batch_done` to the session's, and its hash and stream expire at `expires_at`; the owner's
-- batch index lives at least as long.
-- batch: {id, key = batch:{id}, events = batch:{id}:events, open = batches:open,
--         open_owner = batches:open:{owner}, index = batches:owner:{owner},
--         session_events = session:{owner}:events}
local function end_batch(batch, status, expires_at, session_ttl_ms)
  redis.call("SREM", batch.open, batch.id)
  redis.call("SREM", batch.open_owner, batch.id)
  append_event(batch.events, { "event", "done", "batch_id", batch.id, "status", status })
  append_event(batch.session_events, { "event", "batch_done", "batch_id", batch.id, "status", status })
  redis.call("PEXPIRE", batch.session_events, session_ttl_ms)
  redis.call("PEXPIREAT", batch.key, expires_at)
  redis.call("PEXPIREAT", batch.events, expires_at)
  expire_not_before(batch.index, expires_at)
end
