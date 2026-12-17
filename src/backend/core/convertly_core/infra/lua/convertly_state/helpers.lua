-- The helpers of the convertly_state library: local functions every function of the library
-- may call. The loader (convertly_core.infra.functions) puts this file first, then every other
-- file of this folder, one function each, so a helper is declared here once, before any helper
-- that calls it. A helper that reads a function's KEYS and ARGV in another function's layout
-- (`cancel_at`, `release_held_at`, ...) is passed them: they are the callback's parameters.

-- About how many entries each event stream keeps (trimmed with MAXLEN ~); equals
-- EVENTS_MAXLEN in convertly_core.infra.scripts (a test checks it).
local EVENTS_MAXLEN = 1000

-- `append_event` appends `fields` (a flat field/value list) to one stream, trimmed to about
-- EVENTS_MAXLEN entries; the caller sets the stream's expiry.
local function append_event(stream, fields)
  return redis.call('XADD', stream, 'MAXLEN', '~', EVENTS_MAXLEN, '*', unpack(fields))
end

-- `emit` appends a conversion's event to its stream and to its session's stream. The
-- conversion's stream lives until the conversion expires, the session's stream as long as the
-- session (`session_ttl_ms`). The event of a batch item carries `batch_id` (the conversion's
-- `batch` field), read with `expires_at` in one HMGET. An item a later batch reuses is already
-- succeeded and emits nothing more, so no event of that batch carries another batch's id.
local function emit(conv_key, conv_events, session_events, session_ttl_ms, fields)
  local conv = redis.call('HMGET', conv_key, 'batch', 'expires_at')
  if conv[1] then
    fields[#fields + 1] = 'batch_id'
    fields[#fields + 1] = conv[1]
  end
  append_event(conv_events, fields)
  if conv[2] then redis.call('PEXPIREAT', conv_events, conv[2]) end
  append_event(session_events, fields)
  redis.call('PEXPIRE', session_events, session_ttl_ms)
end

-- Whether `worker` holds the lease ('' skips the
-- worker check, for the API and the scheduler).
local function holds(conv_key, worker)
  if redis.call('HGET', conv_key, 'status') ~= 'in_progress' then return false end
  return worker == '' or redis.call('HGET', conv_key, 'worker') == worker
end

-- For the functions that queue a conversion (create_conversion, requeue, ...): put
-- the session on the round-robin list unless it is already there (each session once).
local function join_rotation(sessions_key, owner)
  if not redis.call('LPOS', sessions_key, owner) then redis.call('RPUSH', sessions_key, owner) end
end

-- Functions for keys that must live at least until a time: an owner's index, a batch's keys.
-- `expire_not_before` sets `key` to expire at `at` (epoch ms) unless it already lives longer:
-- plainly when it has no expiry (GT never sets a TTL on a key without one), with GT otherwise,
-- so it never shortens.
local function expire_not_before(key, at)
  if redis.call('PTTL', key) < 0 then
    redis.call('PEXPIREAT', key, at)
  else
    redis.call('PEXPIREAT', key, at, 'GT')
  end
end

-- `keep_listed`, which the finishing functions (succeed, finish, cancel) use, keeps a finished
-- conversion in its owner's index as long as it lives. The id is added back with its
-- `created_at` (the index may have expired while the conversion queued or ran), then the
-- index lives at least until the conversion's new `expires_at`.
local function keep_listed(conv_key, index_key, conv_id, expires_at)
  redis.call('ZADD', index_key, redis.call('HGET', conv_key, 'created_at'), conv_id)
  expire_not_before(index_key, expires_at)
end

-- For the functions that check the active-conversions limit (create_conversion,
-- create_batch, release_held): drop from the owner's
-- active set the listed members whose conversion is gone or finished, so a lost removal heals
-- itself. A member added since the caller read the set is new, so active, and is kept.
-- members: list of {key = conv:{member}, id = member}
local function prune_active(active, members)
  for _, member in ipairs(members) do
    local status = redis.call('HGET', member.key, 'status')
    if status ~= 'not_started' and status ~= 'in_progress' then
      redis.call('SREM', active, member.id)
    end
  end
end

-- Create the file record, index it, take a blob reference and
-- count its size against the owner's storage quota (`quota_key`), which then lives at least as
-- long as the file. `fields` is the file hash's flat field/value list; `created_at` and
-- `expires_at` are epoch ms.
local function take_file(file_key, owner_key, blob_key, expiry_key, orphan_key, quota_key,
                         id, created_at, expires_at, sha256, size, fields)
  redis.call('HSET', file_key, unpack(fields))
  redis.call('ZADD', owner_key, created_at, id)
  redis.call('HINCRBY', blob_key, 'refs', 1)
  redis.call('HSETNX', blob_key, 'size', size)
  redis.call('HSETNX', blob_key, 'created_at', created_at)
  redis.call('ZADD', expiry_key, expires_at, id)
  redis.call('ZREM', orphan_key, sha256)
  redis.call('HINCRBY', quota_key, 'bytes', size)
  -- GT never sets an expiry on a key without one, so the first take sets it plainly.
  if redis.call('PTTL', quota_key) < 0 then
    redis.call('PEXPIREAT', quota_key, expires_at)
  else
    redis.call('PEXPIREAT', quota_key, expires_at, 'GT')
  end
end

-- `take_file` unless the file would take the owner past `quota` bytes: true taken, false
-- refused. A refused file whose blob nothing else references (no blob:{sha}) puts the blob on
-- blobs:orphan (`orphan_key`), so the cleanup deletes its bytes.
local function take_file_within_quota(quota, file_key, owner_key, blob_key, expiry_key,
                                      orphan_key, quota_key, id, created_at, expires_at, sha256,
                                      size, fields)
  local used = tonumber(redis.call('HGET', quota_key, 'bytes')) or 0
  if used + tonumber(size) > tonumber(quota) then
    if redis.call('EXISTS', blob_key) == 0 then
      redis.call('ZADD', orphan_key, created_at, sha256)
    end
    return false
  end
  take_file(file_key, owner_key, blob_key, expiry_key, orphan_key, quota_key,
            id, created_at, expires_at, sha256, size, fields)
  return true
end

-- `live_file` is true when file:{id} (`file_key`) is
-- `owner`'s and unexpired at `now`.
local function live_file(file_key, owner, now)
  local file = redis.call('HMGET', file_key, 'owner', 'expires_at')
  return file[1] == owner and file[2] and tonumber(file[2]) > now
end

-- For cancel and cancel_batch: cancel a conversion for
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
  redis.call('HDEL', conv.key, 'queue_position')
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

-- `cancel_at` runs `cancel` on the 8 KEYS after KEYS[key_base], as `cancel_args` (Python)
-- lays them out: conv:{id}, file:{source}:pins, convs:running, pending:{queue}:{owner},
-- conv:{id}:events, session:{owner}:events, convs:owner:{owner}, convs:active:{owner}.
local function cancel_at(KEYS, key_base, conv_id, now, expires_at, session_ttl_ms)
  local k = key_base
  return cancel({id = conv_id, key = KEYS[k + 1], pins = KEYS[k + 2], running = KEYS[k + 3],
                 pending = KEYS[k + 4], events = KEYS[k + 5], session_events = KEYS[k + 6],
                 index = KEYS[k + 7], active = KEYS[k + 8]}, now, expires_at, session_ttl_ms)
end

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
  local free = tonumber(held.limit) - redis.call('SCARD', held.active)
  local released = 0
  for _, candidate in ipairs(candidates) do
    if free <= 0 or redis.call('LINDEX', held.list, 0) ~= candidate.id then break end
    redis.call('LPOP', held.list)
    local conv = redis.call('HMGET', candidate.conv, 'status', 'stage')
    if conv[1] == 'not_started' and conv[2] == 'held' then
      redis.call('HSET', candidate.conv, 'stage', 'queued', 'queued_at', held.now)
      redis.call('SADD', held.active, candidate.id)
      redis.call('PEXPIRE', held.active, held.ttl)
      redis.call('RPUSH', candidate.pending, candidate.id)
      join_rotation(candidate.sessions, held.owner)
      emit(candidate.conv, candidate.events, held.session_events, held.ttl,
           {'event', 'progress', 'conversion_id', candidate.id, 'stage', 'queued'})
      released = released + 1
      free = free - 1
    end
  end
  if released > 0 then redis.call('HSET', held.batch, 'released_at', held.now) end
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
    owner = ARGV[arg_base + 1], limit = ARGV[arg_base + 2], ttl = ARGV[arg_base + 3],
    now = ARGV[arg_base + 4], active = KEYS[key_base + 1], list = KEYS[key_base + 2],
    session_events = KEYS[key_base + 3], batch = KEYS[key_base + 4],
  }
  local member_count = tonumber(ARGV[arg_base + 5])
  local members = {}
  for index = 1, member_count do
    members[index] = {key = KEYS[key_base + 4 + index], id = ARGV[arg_base + 5 + index]}
  end
  local candidates = {}
  local first_key = key_base + 4 + member_count
  local first_arg = arg_base + 5 + member_count
  for index = 1, #ARGV - first_arg do
    local base = first_key + (index - 1) * 4
    candidates[index] = {
      id = ARGV[first_arg + index], conv = KEYS[base + 1], events = KEYS[base + 2],
      pending = KEYS[base + 3], sessions = KEYS[base + 4],
    }
  end
  return release_held(held, members, candidates)
end

-- For the functions that store a new batch (create_batch, store_unpacking):
-- count it among its owner's open (unfinished) batches and list it in the owner's index.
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
    local status = redis.call('HGET', other.key, 'status')
    if status ~= 'unpacking' and status ~= 'in_progress' then
      redis.call('SREM', open.owner, other.id)
    end
  end
  if redis.call('SCARD', open.owner) >= limit then return false end
  redis.call('SADD', open.all, batch.id)
  redis.call('SADD', open.owner, batch.id)
  redis.call('PEXPIRE', open.owner, open.ttl)
  redis.call('ZADD', open.index, batch.created_at, batch.id)
  redis.call('PERSIST', open.index)
  return true
end

-- `open_batch_at` runs `open_batch` for the batch of ARGV[batch_arg] (a JSON object
-- {id, hash = {...}}) on the M open batches listed from KEYS[key_base + 1] (batch:{id} each)
-- and ARGV[arg_base + 1] (their ids), M being ARGV[count_arg].
local function open_batch_at(KEYS, ARGV, open, batch, limit, key_base, arg_base, count)
  local listed = {}
  for index = 1, count do
    listed[index] = {key = KEYS[key_base + index], id = ARGV[arg_base + index]}
  end
  return open_batch(open, listed, {id = batch.id, created_at = batch.hash.created_at}, limit)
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
    if not live_file(KEYS[items.key_base + 2 * index - 1], items.owner, now) then return false end
  end
  return true
end

local function add_items(KEYS, ARGV, items, order)
  local item_keys = items.key_base + 2 * items.sources
  for index = 1, items.count do
    local item = cjson.decode(ARGV[items.arg_base + index])
    local conv, events = KEYS[item_keys + 2 * index - 1], KEYS[item_keys + 2 * index]
    for field, value in pairs(item.hash) do redis.call('HSET', conv, field, value) end
    redis.call('SADD', KEYS[items.key_base + 2 * item.source], item.id)
    redis.call('ZADD', items.index, item.hash.created_at, item.id)
    redis.call('RPUSH', items.held, item.id)
    emit(conv, events, items.session_events, items.ttl,
         {'event', 'progress', 'conversion_id', item.id, 'stage', 'held'})
  end
  if items.count > 0 then expire_not_before(items.index, items.expires_at) end
  for _, item_id in ipairs(order) do redis.call('RPUSH', items.list, item_id) end
end

-- What every batch's end shares once its final status is stored (finish_batch, end_unpack).
-- The batch leaves `batches:open` and its owner's open batches, emits `done` to its stream and
-- `batch_done` to the session's, and its hash and stream expire at `expires_at`; the owner's
-- batch index lives at least as long.
-- batch: {id, key = batch:{id}, events = batch:{id}:events, open = batches:open,
--         open_owner = batches:open:{owner}, index = batches:owner:{owner},
--         session_events = session:{owner}:events}
local function end_batch(batch, status, expires_at, session_ttl_ms)
  redis.call('SREM', batch.open, batch.id)
  redis.call('SREM', batch.open_owner, batch.id)
  append_event(batch.events, {'event', 'done', 'batch_id', batch.id, 'status', status})
  append_event(batch.session_events,
               {'event', 'batch_done', 'batch_id', batch.id, 'status', status})
  redis.call('PEXPIRE', batch.session_events, session_ttl_ms)
  redis.call('PEXPIREAT', batch.key, expires_at)
  redis.call('PEXPIREAT', batch.events, expires_at)
  expire_not_before(batch.index, expires_at)
end
