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

-- `release_held_at` runs `release_held` on arguments laid out by `release_held_args` (Python),
-- starting after KEYS[key_base] and ARGV[arg_base], up to the end of ARGV:
-- KEYS: convs:active:{owner}, batch:{id}:held, session:{owner}:events, batch:{id}, then
--       conv:{member} of each listed active member, then per candidate: conv:{id},
--       conv:{id}:events, pending:{queue}:{owner}, pending:{queue}:sessions
-- ARGV: owner, the active-conversions limit, session TTL (ms), now, the number m of listed
--       members, the m member ids, then the candidate ids (in the order of their KEYS)
local function release_held_at(KEYS, ARGV, key_base, arg_base)
  local held = {
    owner = ARGV[arg_base + 1],
    limit = ARGV[arg_base + 2],
    ttl = ARGV[arg_base + 3],
    now = ARGV[arg_base + 4],
    active = KEYS[key_base + 1],
    list = KEYS[key_base + 2],
    session_events = KEYS[key_base + 3],
    batch = KEYS[key_base + 4],
  }
  local member_count = tonumber(ARGV[arg_base + 5])
  local members = {}
  for index = 1, member_count do
    members[index] = { key = KEYS[key_base + 4 + index], id = ARGV[arg_base + 5 + index] }
  end
  local candidates = {}
  local first_key = key_base + 4 + member_count
  local first_arg = arg_base + 5 + member_count
  for index = 1, #ARGV - first_arg do
    local base = first_key + (index - 1) * 4
    candidates[index] = {
      id = ARGV[first_arg + index],
      conv = KEYS[base + 1],
      events = KEYS[base + 2],
      pending = KEYS[base + 3],
      sessions = KEYS[base + 4],
    }
  end
  return release_held(held, members, candidates)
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

-- `open_batch_at` runs `open_batch` for `batch` (a decoded JSON object {id, hash = {...}}) on
-- the `count` open batches listed from KEYS[key_base + 1] (batch:{id} each) and
-- ARGV[arg_base + 1] (their ids).
local function open_batch_at(KEYS, ARGV, open, batch, limit, key_base, arg_base, count)
  local listed = {}
  for index = 1, count do
    listed[index] = { key = KEYS[key_base + index], id = ARGV[arg_base + index] }
  end
  return open_batch(open, listed, { id = batch.id, created_at = batch.hash.created_at }, limit)
end

-- For the functions that create a batch's items (create_batch for a file batch,
-- create_unpacked for a zip batch's). Both lay out the items' KEYS from KEYS[key_base + 1]:
-- file:{id} and file:{id}:pins per source (S of them), then conv:{id} and conv:{id}:events per
-- new item (N); and their ARGV from ARGV[arg_base + 1]: the N items, each a JSON object
-- {id, hash = {...}, source = <index of its source, 1-based>}.
-- `sources_live` is true when every source is the owner's and unexpired at `now`.
-- `add_items` stores every new item as a `not_started` conversion with stage `held`: its source
-- is pinned, it joins the owner's index (kept at least until `expires_at`, the items' latest)
-- and the batch's held list and gets a `progress` / `held` event. Then the batch's items list
-- gets every id of `order` (reused items, an earlier succeeded conversion, only take their place
-- there).
-- items: {owner, ttl, expires_at, list = batch:{id}:items, held = batch:{id}:held,
--         index = convs:owner:{owner}, session_events = session:{owner}:events,
--         sources = S, count = N, key_base, arg_base}
local function sources_live(KEYS, items, now)
  for index = 1, items.sources do
    if not live_file(KEYS[items.key_base + 2 * index - 1], items.owner, now) then
      return false
    end
  end
  return true
end

local function add_items(KEYS, ARGV, items, order)
  local item_keys = items.key_base + 2 * items.sources
  for index = 1, items.count do
    local item = cjson.decode(ARGV[items.arg_base + index])
    local conv, events = KEYS[item_keys + 2 * index - 1], KEYS[item_keys + 2 * index]
    set_fields(conv, item.hash)
    redis.call("SADD", KEYS[items.key_base + 2 * item.source], item.id)
    redis.call("ZADD", items.index, item.hash.created_at, item.id)
    redis.call("RPUSH", items.held, item.id)
    emit(
      conv,
      events,
      items.session_events,
      items.ttl,
      { "event", "progress", "conversion_id", item.id, "stage", "held" }
    )
  end
  if items.count > 0 then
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
