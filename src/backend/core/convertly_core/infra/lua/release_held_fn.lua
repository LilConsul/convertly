-- Functions the scripts that release held batch items embed (the API's create_batch, the
-- scheduler's RELEASE_HELD).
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
-- Runs after join_rotation_fn.lua, emit_fn.lua and prune_active_fn.lua.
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

-- `release_held_at` runs `release_held` on arguments laid out by `release_held_args` (scripts.py),
-- starting after KEYS[key_base] and ARGV[arg_base], up to the end of ARGV:
-- KEYS: convs:active:{owner}, batch:{id}:held, session:{owner}:events, batch:{id}, then
--       conv:{member} of each listed active member, then per candidate: conv:{id},
--       conv:{id}:events, pending:{queue}:{owner}, pending:{queue}:sessions
-- ARGV: owner, the active-conversions limit, session TTL (ms), now, the number m of listed
--       members, the m member ids, then the candidate ids (in the order of their KEYS)
local function release_held_at(key_base, arg_base)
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
