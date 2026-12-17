#!lua name=convertly_state

-- The convertly_state library: the functions that use a shared helper or that more than one
-- service calls (convertly_core.infra.scripts names each one). The helpers are local functions
-- declared once, before the functions that use them; a helper that reads a function's KEYS and
-- ARGV in another function's layout (`cancel_at`, `release_held_at`, ...) is passed them.
-- Every function documents its KEYS, ARGV and return value. Keep each compatible within a
-- release (add ARGV only at the end); an incompatible change takes a new function name.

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

-- Take a file reference. It never touches files:hash (upload dedupe belongs to the API).
-- KEYS: file:{id}, files:owner:{owner}, blob:{sha}, files:expiry, blobs:orphan, quota:{owner}
-- ARGV: id, created_at, expires_at, sha256, size, then the file hash's field/value pairs.
redis.register_function{function_name = 'take_file', callback = function(KEYS, ARGV)
  take_file(KEYS[1], KEYS[2], KEYS[3], KEYS[4], KEYS[5], KEYS[6],
            ARGV[1], ARGV[2], ARGV[3], ARGV[4], ARGV[5], {unpack(ARGV, 6)})
  return 1
end}

-- Release a file reference: 1 released, 0 gone or not the owner's, -1 pinned by a conversion
-- (file:{id}:pins) or by a zip batch still unpacking it (file:{id}:unpacking).
-- At 0 references the blob waits in blobs:orphan for the cleanup job. The file's size leaves
-- the owner's storage quota, never below 0: at 0 the key goes (it may already have expired).
-- KEYS: file:{id}, file:{id}:pins, files:expiry, files:owner:{owner}, files:hash:{owner}:{sha},
--       blob:{sha}, blobs:orphan, quota:{owner}, file:{id}:unpacking
-- ARGV: id, owner to check ('' skips the check), now, sha256
redis.register_function{function_name = 'release_file', callback = function(KEYS, ARGV)
  local owner = redis.call('HGET', KEYS[1], 'owner')
  if not owner then return 0 end
  if ARGV[2] ~= '' and owner ~= ARGV[2] then return 0 end
  if redis.call('SCARD', KEYS[2]) > 0 or redis.call('SCARD', KEYS[9]) > 0 then return -1 end
  local size = tonumber(redis.call('HGET', KEYS[1], 'size')) or 0
  redis.call('DEL', KEYS[1])
  redis.call('ZREM', KEYS[3], ARGV[1])
  redis.call('ZREM', KEYS[4], ARGV[1])
  if redis.call('GET', KEYS[5]) == ARGV[1] then redis.call('DEL', KEYS[5]) end
  if redis.call('HINCRBY', KEYS[6], 'refs', -1) <= 0 then
    redis.call('ZADD', KEYS[7], ARGV[3], ARGV[4])
  end
  if redis.call('HINCRBY', KEYS[8], 'bytes', -size) <= 0 then redis.call('DEL', KEYS[8]) end
  return 1
end, flags = {'allow-oom'}}

-- Create an upload record for a zip entry the unpacking worker extracted, under the id it derived
-- from the batch and the entry's index, and record in the batch how far it extracted, so whoever
-- ends the batch (a cancel, the scheduler's timeout, the worker) finds every file taken for it.
-- Returns 1 taken; 0 when `file:{id}` already exists (a redelivered job: nothing is done, nothing
-- is charged); -1 when the file would take the session past its storage quota
-- (`take_file_within_quota`); -2 when the batch no longer unpacks (cancelled, failed, gone):
-- nothing is taken, so nothing outlives it.
-- `extracted` never goes down: it is one past the highest entry index taken.
-- A refused file whose blob nothing references puts the blob on blobs:orphan.
-- KEYS: the TAKE_FILE keys (quota:{owner} last), then batch:{id}
-- ARGV: the quota in bytes, the entry's index, then the TAKE_FILE arguments
redis.register_function{function_name = 'take_upload', callback = function(KEYS, ARGV)
  local batch_key = KEYS[7]
  if redis.call('HGET', batch_key, 'status') ~= 'unpacking' then
    if redis.call('EXISTS', KEYS[3]) == 0 then
      redis.call('ZADD', KEYS[5], ARGV[4], ARGV[6])
    end
    return -2
  end
  if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
  if not take_file_within_quota(ARGV[1], KEYS[1], KEYS[2], KEYS[3], KEYS[4], KEYS[5], KEYS[6],
                                ARGV[3], ARGV[4], ARGV[5], ARGV[6], ARGV[7], {unpack(ARGV, 8)}) then
    return -1
  end
  local next_index = tonumber(ARGV[2]) + 1
  if next_index > (tonumber(redis.call('HGET', batch_key, 'extracted')) or 0) then
    redis.call('HSET', batch_key, 'extracted', next_index)
  end
  return 1
end}

-- Create an upload record unless this session already has the same content: the new file's id,
-- the existing file's id, or -1 when the upload would take the session past its storage quota
-- (`take_file_within_quota`). files:hash expires with the file it points to, so a hit is always
-- an unexpired file; a hit adds nothing, so it passes whatever the quota.
-- KEYS: files:hash, then the TAKE_FILE keys (quota:{owner} last).
-- ARGV: the quota in bytes, then the TAKE_FILE arguments.
redis.register_function{function_name = 'create_upload', callback = function(KEYS, ARGV)
  local existing = redis.call('GET', KEYS[1])
  if existing then return existing end
  if not take_file_within_quota(ARGV[1], KEYS[2], KEYS[3], KEYS[4], KEYS[5], KEYS[6], KEYS[7],
                                ARGV[2], ARGV[3], ARGV[4], ARGV[5], ARGV[6], {unpack(ARGV, 7)}) then
    return -1
  end
  redis.call('SET', KEYS[1], ARGV[2], 'PXAT', ARGV[4])
  return ARGV[2]
end}

-- Pin an unexpired file of this owner to a new conversion, create the conversion and queue it
-- at the back of the owner's pending list (the owner joins the round-robin list once):
-- 1 created, 0 when the file is gone, expired or another session's, -2 when the owner already
-- has the limit of active (queued or running) conversions. The active set first drops the
-- members the caller listed whose conversion is gone or finished (`prune_active`); a created
-- conversion joins it and the set lives a session TTL from this create. The owner's index keeps
-- living until the newest conversion expires (`expire_not_before`); finishing scripts extend it
-- further. Old entries stay: the list walk drops those whose conversion is gone.
-- Emits a ``progress`` / ``queued`` event.
-- KEYS: file:{id}, file:{id}:pins, conv:{id}, convs:owner, pending:{queue}:{owner},
-- pending:{queue}:sessions, conv:{id}:events, session:{owner}:events, convs:active:{owner},
-- then conv:{member} of each listed member of the active set
-- ARGV: owner, now, conversion id, created_at, expires_at, session TTL in ms (the session
-- event stream's and the active set's), the active-conversions limit, the number n of listed
-- members, the n member ids (in the order of their KEYS), then the conversion hash's
-- field/value pairs.
redis.register_function{function_name = 'create_conversion', callback = function(KEYS, ARGV)
  local f = redis.call('HMGET', KEYS[1], 'owner', 'expires_at')
  if f[1] ~= ARGV[1] or not f[2] or tonumber(f[2]) <= tonumber(ARGV[2]) then return 0 end
  local listed = tonumber(ARGV[8])
  local members = {}
  for index = 1, listed do members[index] = {key = KEYS[9 + index], id = ARGV[8 + index]} end
  prune_active(KEYS[9], members)
  if redis.call('SCARD', KEYS[9]) >= tonumber(ARGV[7]) then return -2 end
  redis.call('SADD', KEYS[9], ARGV[3])
  redis.call('PEXPIRE', KEYS[9], ARGV[6])
  redis.call('SADD', KEYS[2], ARGV[3])
  redis.call('HSET', KEYS[3], unpack(ARGV, 9 + listed))
  redis.call('ZADD', KEYS[4], ARGV[4], ARGV[3])
  expire_not_before(KEYS[4], ARGV[5])
  redis.call('RPUSH', KEYS[5], ARGV[3])
  join_rotation(KEYS[6], ARGV[1])
  emit(KEYS[3], KEYS[7], KEYS[8], ARGV[6],
       {'event', 'progress', 'conversion_id', ARGV[3], 'stage', 'queued'})
  return 1
end}

-- Start the next attempt: 1 started, 0 not this attempt's turn (already ran, a later one is
-- due, or finished), -1 a queued conversion with a cancel request (nothing changes; the caller
-- cancels it). A running one with a cancel request is stopped by its own worker, so a copy of
-- its attempt is skipped like any other duplicate.
-- Emits a `progress` / `converting` event.
-- KEYS: conv:{id}, convs:running, conv:{id}:events, session:{owner}:events
-- ARGV: conv id, attempt, worker, now, session TTL (ms)
redis.register_function{function_name = 'start', callback = function(KEYS, ARGV)
  local status = redis.call('HGET', KEYS[1], 'status')
  if status ~= 'not_started' and status ~= 'in_progress' then return 0 end
  if status == 'not_started' and redis.call('HGET', KEYS[1], 'cancel') == '1' then return -1 end
  local attempts = tonumber(redis.call('HGET', KEYS[1], 'attempts') or '0')
  if attempts ~= tonumber(ARGV[2]) - 1 then return 0 end
  redis.call('HSET', KEYS[1], 'status', 'in_progress', 'attempts', ARGV[2], 'worker', ARGV[3],
    'started_at', ARGV[4], 'stage', 'converting', 'percent', 0)
  redis.call('HDEL', KEYS[1], 'queue_position', 'step')
  redis.call('ZADD', KEYS[2], ARGV[4], ARGV[1])
  emit(KEYS[1], KEYS[3], KEYS[4], ARGV[5],
       {'event', 'progress', 'conversion_id', ARGV[1], 'stage', 'converting', 'percent', '0'})
  return 1
end}

-- Report progress of a running conversion: 1, or 0 when the worker no longer holds the lease
-- (nothing changes, nothing is emitted). Emits a `progress` event.
-- KEYS: conv:{id}, conv:{id}:events, session:{owner}:events
-- ARGV: conv id, worker, stage, step ('' for none), percent, session TTL (ms)
redis.register_function{function_name = 'progress', callback = function(KEYS, ARGV)
  if not holds(KEYS[1], ARGV[2]) then return 0 end
  redis.call('HSET', KEYS[1], 'stage', ARGV[3], 'percent', ARGV[5])
  local fields = {'event', 'progress', 'conversion_id', ARGV[1], 'stage', ARGV[3],
                  'percent', ARGV[5]}
  if ARGV[4] == '' then
    redis.call('HDEL', KEYS[1], 'step')
  else
    redis.call('HSET', KEYS[1], 'step', ARGV[4])
    table.insert(fields, 'step')
    table.insert(fields, ARGV[4])
  end
  emit(KEYS[1], KEYS[2], KEYS[3], ARGV[6], fields)
  return 1
end}

-- Store the result, mark the conversion succeeded, unpin its source and let it expire at the
-- new `expires_at` (FILE_TTL after finishing; set on the hash before emitting, since `emit`
-- expires the event stream from it), keeping it in the owner's index that long: 1, or 0
-- when the worker no longer holds the lease (then nothing changes, the result is not stored).
-- Emits a `done` / `succeeded` event. The result counts against the owner's storage quota but
-- is never refused for it: the conversion is done, so it may take the session past the quota.
-- The conversion leaves the owner's active set (the active-conversions limit).
-- KEYS: conv:{id}, the TAKE_FILE keys, file:{source}:pins, convs:running,
--       conv:{id}:events, session:{owner}:events, convs:active:{owner},
--       reuse:{owner}:{reuse_key} when the conversion has a reuse key, and last convs:owner:{owner}
-- ARGV: conv id, worker, now, expires_at, session TTL (ms), the converter's report as JSON
--       ('' when it reported nothing: no `report` field is set), then the TAKE_FILE arguments
--       of the result.
redis.register_function{function_name = 'succeed', callback = function(KEYS, ARGV)
  if not holds(KEYS[1], ARGV[2]) then return 0 end
  take_file(KEYS[2], KEYS[3], KEYS[4], KEYS[5], KEYS[6], KEYS[7],
            ARGV[7], ARGV[8], ARGV[9], ARGV[10], ARGV[11], {unpack(ARGV, 12)})
  redis.call('HSET', KEYS[1], 'status', 'succeeded', 'result_file', ARGV[7],
    'finished_at', ARGV[3], 'percent', 100, 'expires_at', ARGV[4])
  if ARGV[6] ~= '' then redis.call('HSET', KEYS[1], 'report', ARGV[6]) end
  redis.call('HDEL', KEYS[1], 'queue_position', 'step')
  redis.call('SREM', KEYS[8], ARGV[1])
  redis.call('ZREM', KEYS[9], ARGV[1])
  redis.call('SREM', KEYS[12], ARGV[1])
  redis.call('PEXPIREAT', KEYS[1], ARGV[4])
  keep_listed(KEYS[1], KEYS[#KEYS], ARGV[1], ARGV[4])
  if #KEYS == 14 then redis.call('SET', KEYS[13], ARGV[1], 'PXAT', ARGV[4]) end
  emit(KEYS[1], KEYS[10], KEYS[11], ARGV[5],
       {'event', 'done', 'conversion_id', ARGV[1], 'status', 'succeeded', 'result_file', ARGV[7]})
  return 1
end}

-- Fail or cancel a conversion, unpin its source and let it expire at the new `expires_at`
-- (FILE_TTL after finishing; set on the hash before emitting, since `emit` expires the event
-- stream from it), keeping it in the owner's index that long: 1, or 0 when it may not.
-- A worker needs the lease; without a worker ('', the API and the scheduler) any conversion
-- that is not finished yet may be finished, a queued one is also taken off its pending list.
-- Emits a `done` event carrying the status and the errors. The conversion leaves the owner's
-- active set.
-- KEYS: conv:{id}, file:{source}:pins, convs:running, pending:{queue}:{owner},
--       conv:{id}:events, session:{owner}:events, convs:owner:{owner}, convs:active:{owner}
-- ARGV: conv id, status, worker or '', errors (JSON), now, expires_at, session TTL (ms),
--       required status or '' (finish only a conversion that is still in that status)
redis.register_function{function_name = 'finish', callback = function(KEYS, ARGV)
  if ARGV[8] ~= '' and redis.call('HGET', KEYS[1], 'status') ~= ARGV[8] then return 0 end
  if ARGV[3] == '' then
    local status = redis.call('HGET', KEYS[1], 'status')
    if status ~= 'not_started' and status ~= 'in_progress' then return 0 end
  elseif not holds(KEYS[1], ARGV[3]) then
    return 0
  end
  redis.call('HSET', KEYS[1], 'status', ARGV[2], 'errors', ARGV[4], 'finished_at', ARGV[5],
    'expires_at', ARGV[6])
  redis.call('HDEL', KEYS[1], 'queue_position')
  redis.call('SREM', KEYS[2], ARGV[1])
  redis.call('ZREM', KEYS[3], ARGV[1])
  redis.call('LREM', KEYS[4], 0, ARGV[1])
  redis.call('SREM', KEYS[8], ARGV[1])
  redis.call('PEXPIREAT', KEYS[1], ARGV[6])
  keep_listed(KEYS[1], KEYS[7], ARGV[1], ARGV[6])
  emit(KEYS[1], KEYS[5], KEYS[6], ARGV[7],
       {'event', 'done', 'conversion_id', ARGV[1], 'status', ARGV[2], 'errors', ARGV[4]})
  return 1
end}

-- Cancel a conversion for its owner (see `cancel`): 'cancelled', 'requested', or the
-- finished status it has ('' when the conversion is gone).
-- KEYS: conv:{id}, file:{source}:pins, convs:running, pending:{queue}:{owner},
--       conv:{id}:events, session:{owner}:events, convs:owner:{owner}, convs:active:{owner}
-- ARGV: conv id, now, expires_at (FILE_TTL after now), session TTL (ms)
redis.register_function{function_name = 'cancel', callback = function(KEYS, ARGV)
  return cancel_at(KEYS, 0, ARGV[1], ARGV[2], ARGV[3], ARGV[4])
end}

-- Cancel every unfinished item of a batch at once, so the scheduler never releases one in the
-- middle: its held list is deleted first, then each item is cancelled as `DELETE
-- /conversions/{id}` cancels it (`cancel_at`): held and queued ones at once, running ones get a
-- cancel request. Returns how many are still running (requested).
-- KEYS: batch:{id}:held, then the 8 KEYS of `cancel_args` (Python) per item
-- ARGV: now, expires_at (FILE_TTL after now), session TTL (ms), then the item ids, in the order
--       of their KEYS
redis.register_function{function_name = 'cancel_batch', callback = function(KEYS, ARGV)
  local now, expires_at, ttl = ARGV[1], ARGV[2], ARGV[3]
  redis.call('DEL', KEYS[1])
  local running = 0
  for index = 1, #ARGV - 3 do
    local base = 1 + (index - 1) * 8
    if cancel_at(KEYS, base, ARGV[3 + index], now, expires_at, ttl) == 'requested' then
      running = running + 1
    end
  end
  return running
end}

-- Put a running conversion back at the front of its session's pending list, `attempts` kept,
-- its progress cleared (`worker`, `percent`, `step`, `started_at`; the stage is `queued`) and
-- the session on the round-robin list if it is not there: 1, or 0 without the lease.
-- Emits a `progress` / `queued` event.
-- KEYS: conv:{id}, convs:running, pending:{queue}:{owner}, pending:{queue}:sessions,
--       conv:{id}:events, session:{owner}:events
-- ARGV: conv id, worker or '', owner, session TTL (ms)
redis.register_function{function_name = 'requeue', callback = function(KEYS, ARGV)
  if not holds(KEYS[1], ARGV[2]) then return 0 end
  redis.call('HSET', KEYS[1], 'status', 'not_started', 'stage', 'queued')
  redis.call('HDEL', KEYS[1], 'worker', 'percent', 'step', 'started_at')
  redis.call('ZREM', KEYS[2], ARGV[1])
  redis.call('LPUSH', KEYS[3], ARGV[1])
  join_rotation(KEYS[4], ARGV[3])
  emit(KEYS[1], KEYS[5], KEYS[6], ARGV[4],
       {'event', 'progress', 'conversion_id', ARGV[1], 'stage', 'queued'})
  return 1
end}

-- Release a queue message a dead stream consumer held: ack it and, when its attempt never
-- started (`not_started` with `attempts == attempt - 1`) and the conversion is not on its
-- pending list, put it back at the front of that list (and the session in rotation), or nothing
-- would ever run it again. 1 put back, 0 only acked.
-- KEYS: queue:{queue}, conv:{id}, pending:{queue}:{owner}, pending:{queue}:sessions
-- ARGV: consumer group, message id, conv id, attempt, owner
redis.register_function{function_name = 'repend', callback = function(KEYS, ARGV)
  local put_back = 0
  local attempts = tonumber(redis.call('HGET', KEYS[2], 'attempts') or '0')
  if redis.call('HGET', KEYS[2], 'status') == 'not_started'
      and attempts == tonumber(ARGV[4]) - 1
      and not redis.call('LPOS', KEYS[3], ARGV[3]) then
    redis.call('LPUSH', KEYS[3], ARGV[3])
    join_rotation(KEYS[4], ARGV[5])
    put_back = 1
  end
  redis.call('XACK', KEYS[1], ARGV[1], ARGV[2])
  return put_back
end}

-- Set the queue position of a conversion that is still waiting; never create a key. A changed
-- position emits a ``progress`` / ``queued`` event carrying it.
-- KEYS: conv:{id}, conv:{id}:events, session:{owner}:events
-- ARGV: position, conversion id, session event stream TTL in ms
redis.register_function{function_name = 'set_position', callback = function(KEYS, ARGV)
  if redis.call('HGET', KEYS[1], 'status') ~= 'not_started' then return 0 end
  local previous = redis.call('HGET', KEYS[1], 'queue_position')
  redis.call('HSET', KEYS[1], 'queue_position', ARGV[1])
  if previous ~= ARGV[1] then
    emit(KEYS[1], KEYS[2], KEYS[3], ARGV[3],
         {'event', 'progress', 'conversion_id', ARGV[2], 'stage', 'queued',
          'queue_position', ARGV[1]})
  end
  return 1
end}

-- Release held items of one batch into the owner's free active slots (see `release_held`);
-- returns the number released. The scheduler's batches job runs it every tick.
-- KEYS and ARGV: as `release_held_at` reads them, from the start.
redis.register_function{function_name = 'release_held', callback = function(KEYS, ARGV)
  return release_held_at(KEYS, ARGV, 0, 0)
end}

-- Create a file batch and its items at once, then release as many held items as the owner has
-- free active slots: 1 created; 0 when a source file is gone, expired or another session's; -2
-- when the owner already has the limit of open (unfinished) batches. Nothing is written unless it
-- returns 1. The batch is counted among the owner's open batches and listed (`open_batch`), its
-- items stored held (`add_items`).
-- KEYS: batch:{id}, batch:{id}:items, batch:{id}:held, batches:open, batches:owner:{owner},
--       convs:owner:{owner}, session:{owner}:events, batches:open:{owner},
--       then the items' KEYS (`add_items`: S sources, N new items),
--       then batch:{id} per listed open batch of the owner (M),
--       then the KEYS of `release_held_args` (Python) for the first new items
-- ARGV: owner, now, session TTL (ms), the open-batches limit, the batch as a JSON object
--       {id, hash = {...}}, the items' latest expires_at, S, N, M, the batch's ordered item ids as
--       a JSON array, then the N items (`add_items`), the M open batch ids, then the ARGV of
--       `release_held_args`
redis.register_function{function_name = 'create_batch', callback = function(KEYS, ARGV)
  local owner, now, ttl = ARGV[1], tonumber(ARGV[2]), ARGV[3]
  local batch = cjson.decode(ARGV[5])
  local items = {
    owner = owner, ttl = ttl, expires_at = ARGV[6], list = KEYS[2], held = KEYS[3],
    index = KEYS[6], session_events = KEYS[7], sources = tonumber(ARGV[7]),
    count = tonumber(ARGV[8]), key_base = 8, arg_base = 10,
  }
  -- KEYS before the open batches
  local open_keys = items.key_base + 2 * (items.sources + items.count)
  local open_count = tonumber(ARGV[9])

  if not sources_live(KEYS, items, now) then return 0 end
  local open = {all = KEYS[4], owner = KEYS[8], index = KEYS[5], ttl = ttl}
  if not open_batch_at(KEYS, ARGV, open, batch, tonumber(ARGV[4]), open_keys,
                       items.arg_base + items.count, open_count) then
    return -2
  end
  for field, value in pairs(batch.hash) do redis.call('HSET', KEYS[1], field, value) end
  add_items(KEYS, ARGV, items, cjson.decode(ARGV[10]))
  release_held_at(KEYS, ARGV, open_keys + open_count, items.arg_base + items.count + open_count)
  return 1
end}

-- Store a zip batch `unpacking`, with no items yet, and keep its zip until the worker is done
-- with it: 1 stored; 0 when the zip is gone, expired or another session's; -2 when the owner
-- already has the limit of open (unfinished) batches. Nothing is written unless it returns 1.
-- The batch counts among the owner's open batches from now (`open_batch`), and lists itself in
-- file:{zip}:unpacking, which keeps the zip (RELEASE_FILE refuses while it has a member).
-- KEYS: batch:{id}, batches:open, batches:owner:{owner}, batches:open:{owner}, file:{zip},
--       file:{zip}:unpacking, then batch:{id} per listed open batch of the owner (M)
-- ARGV: owner, now, session TTL (ms), the open-batches limit, the batch as a JSON object
--       {id, hash = {...}}, M, then the M open batch ids
redis.register_function{function_name = 'store_unpacking', callback = function(KEYS, ARGV)
  local owner, now, ttl = ARGV[1], tonumber(ARGV[2]), ARGV[3]
  local batch = cjson.decode(ARGV[5])

  if not live_file(KEYS[5], owner, now) then return 0 end
  local open = {all = KEYS[2], owner = KEYS[4], index = KEYS[3], ttl = ttl}
  if not open_batch_at(KEYS, ARGV, open, batch, tonumber(ARGV[4]), 6, 6, tonumber(ARGV[6])) then
    return -2
  end
  for field, value in pairs(batch.hash) do redis.call('HSET', KEYS[1], field, value) end
  redis.call('SADD', KEYS[6], batch.id)
  return 1
end}

-- Create the items of a zip batch the worker unpacked and store what it found (the batch hash
-- it passes overwrites the stored fields: `in_progress`, the skipped pairs, ...), then release
-- as many held items as the owner has free active slots: 1 created; 0 when a file taken from
-- the zip is gone, expired or another session's; 2 when the batch is no longer `unpacking`
-- (another delivery won it, or it was cancelled or failed meanwhile). Nothing is written unless
-- it returns 1. The batch counts among the open batches since the API stored it, so no limit is
-- checked; it leaves file:{zip}:unpacking, since its items pin their own files.
-- KEYS: batch:{id}, batch:{id}:items, batch:{id}:held, convs:owner:{owner},
--       session:{owner}:events, file:{zip}:unpacking,
--       then the items' KEYS (`add_items`: S sources, N new items),
--       then the KEYS of `release_held_args` (Python) for the first new items
-- ARGV: owner, now, session TTL (ms), the batch as a JSON object {id, hash = {...}}, the items'
--       latest expires_at, S, N, the batch's ordered item ids as a JSON array, then the N items
--       (`add_items`), then the ARGV of `release_held_args`
redis.register_function{function_name = 'create_unpacked', callback = function(KEYS, ARGV)
  local owner, now, ttl = ARGV[1], tonumber(ARGV[2]), ARGV[3]
  local batch = cjson.decode(ARGV[4])
  local items = {
    owner = owner, ttl = ttl, expires_at = ARGV[5], list = KEYS[2], held = KEYS[3],
    index = KEYS[4], session_events = KEYS[5], sources = tonumber(ARGV[6]),
    count = tonumber(ARGV[7]), key_base = 6, arg_base = 8,
  }

  if redis.call('HGET', KEYS[1], 'status') ~= 'unpacking' then return 2 end
  if not sources_live(KEYS, items, now) then return 0 end
  for field, value in pairs(batch.hash) do redis.call('HSET', KEYS[1], field, value) end
  add_items(KEYS, ARGV, items, cjson.decode(ARGV[8]))
  redis.call('SREM', KEYS[6], batch.id)
  release_held_at(KEYS, ARGV, items.key_base + 2 * (items.sources + items.count),
                  items.arg_base + items.count)
  return 1
end}

-- End a batch that cannot finish unpacking (the worker failed it, the owner cancelled it, the
-- scheduler timed it out): 1, or 0 when it is no longer `unpacking` (a second caller, or the
-- worker got there first, changes nothing).
-- Stores the final status, `error` (when given), `finished_at` and `expires_at`, then ends the
-- batch like any other (`end_batch`) and drops its pin on the zip (a batch that went on dropped it
-- when its items were created).
-- KEYS: batch:{id}, batch:{id}:events, batches:open, batches:open:{owner},
--       batches:owner:{owner}, session:{owner}:events, file:{zip}:unpacking
-- ARGV: batch id, final status, the error as JSON ('' for none), finished_at, expires_at,
--       session TTL (ms)
redis.register_function{function_name = 'end_unpack', callback = function(KEYS, ARGV)
  if redis.call('HGET', KEYS[1], 'status') ~= 'unpacking' then return 0 end
  redis.call('HSET', KEYS[1], 'status', ARGV[2], 'finished_at', ARGV[4], 'expires_at', ARGV[5])
  if ARGV[3] ~= '' then redis.call('HSET', KEYS[1], 'error', ARGV[3]) end
  redis.call('SREM', KEYS[7], ARGV[1])
  end_batch({id = ARGV[1], key = KEYS[1], events = KEYS[2], open = KEYS[3], open_owner = KEYS[4],
             index = KEYS[5], session_events = KEYS[6]},
            ARGV[2], ARGV[5], ARGV[6])
  return 1
end}

-- Record that a batch's items were counted, and publish the counts if they changed: 1
-- published, 0 unchanged.
-- Publishing stores `summary` and appends a `batch` event to the batch's and the session's
-- streams. The count is recorded as `counted_at` (now) and `counted_at_event`: the newest session
-- event the count saw (`seen`), or this script's own `batch` event when nothing else arrived
-- after `seen`, so the scheduler's own event never makes it count again.
-- KEYS: batch:{id}, batch:{id}:events, session:{owner}:events
-- ARGV: the summary as JSON, batch id, status, session TTL (ms), seen ("" for an empty stream),
--       now
redis.register_function{function_name = 'publish_batch', callback = function(KEYS, ARGV)
  local batch_key, batch_events, session_events = KEYS[1], KEYS[2], KEYS[3]
  local summary, batch_id, status, ttl, seen, now =
    ARGV[1], ARGV[2], ARGV[3], ARGV[4], ARGV[5], ARGV[6]
  local counted = seen
  local published = 0
  if redis.call('HGET', batch_key, 'summary') ~= summary then
    redis.call('HSET', batch_key, 'summary', summary)
    local fields = {'event', 'batch', 'batch_id', batch_id, 'status', status, 'summary', summary}
    append_event(batch_events, fields)
    local own = append_event(session_events, fields)
    redis.call('PEXPIRE', session_events, ttl)
    local newest = redis.call('XREVRANGE', session_events, '+', '-', 'COUNT', 2)
    local before = newest[2] and newest[2][1] or ''
    if before == seen then counted = own end
    published = 1
  end
  redis.call('HSET', batch_key, 'counted_at_event', counted, 'counted_at', now)
  return published
end}

-- Set a batch's final status once every item finished: 1, or 0 when it is already final (a
-- second scheduler tick, or a copy of this one, changes nothing).
-- Stores the status, `finished_at`, `expires_at` and the final summary; its held list (empty by
-- now) is deleted and its item list expires with the batch, which then ends like any other
-- (`end_batch`): it leaves `batches:open` and the owner's open batches, emits `done` to
-- the batch's stream and `batch_done` to the session's.
-- KEYS: batch:{id}, batch:{id}:items, batch:{id}:held, batch:{id}:events, batches:open,
--       batches:open:{owner}, batches:owner:{owner}, session:{owner}:events
-- ARGV: batch id, final status, finished_at, expires_at, session TTL (ms), the summary as JSON
redis.register_function{function_name = 'finish_batch', callback = function(KEYS, ARGV)
  local status, expires_at = ARGV[2], ARGV[4]
  if redis.call('HGET', KEYS[1], 'status') ~= 'in_progress' then return 0 end
  redis.call('HSET', KEYS[1], 'status', status, 'finished_at', ARGV[3], 'expires_at', expires_at,
    'summary', ARGV[6])
  redis.call('DEL', KEYS[3])
  redis.call('PEXPIREAT', KEYS[2], expires_at)
  end_batch({id = ARGV[1], key = KEYS[1], events = KEYS[4], open = KEYS[5], open_owner = KEYS[6],
             index = KEYS[7], session_events = KEYS[8]},
            status, expires_at, ARGV[5])
  return 1
end}
