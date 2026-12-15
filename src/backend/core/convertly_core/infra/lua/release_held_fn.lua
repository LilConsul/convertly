-- A function the scripts that release held batch items embed (the API's create_batch, the
-- scheduler's RELEASE_HELD): move items from the head of `batch:{id}:held` into their queue,
-- as many as the owner has free active slots (`limit` minus the active set's size). The active
-- set first drops the listed members whose conversion is gone or finished, as
-- create_conversion.lua does, so a lost removal heals itself.
-- `candidates` are the head of the held list as the caller read it, in order; each one is
-- released only while it is still the head, so two releases never queue it twice. A head whose
-- conversion is gone or no longer `not_started` / `held` (cancelled meanwhile) is just popped.
-- Releasing: stage `queued`, into the active set, to the back of its pending list, the session
-- onto the rotation, a `progress` / `queued` event. Returns the number released.
-- members: list of {key = conv:{member}, id = member}
-- candidates: list of {id, conv, events, pending, sessions}
-- Runs after join_rotation_fn.lua and emit_fn.lua.
local function release_held(owner, active, held, session_events, limit, ttl, members, candidates)
  for _, member in ipairs(members) do
    local status = redis.call('HGET', member.key, 'status')
    if status ~= 'not_started' and status ~= 'in_progress' then
      redis.call('SREM', active, member.id)
    end
  end
  local free = tonumber(limit) - redis.call('SCARD', active)
  local released = 0
  for _, c in ipairs(candidates) do
    if free <= 0 or redis.call('LINDEX', held, 0) ~= c.id then break end
    redis.call('LPOP', held)
    local f = redis.call('HMGET', c.conv, 'status', 'stage')
    if f[1] == 'not_started' and f[2] == 'held' then
      redis.call('HSET', c.conv, 'stage', 'queued')
      redis.call('SADD', active, c.id)
      redis.call('PEXPIRE', active, ttl)
      redis.call('RPUSH', c.pending, c.id)
      join_rotation(c.sessions, owner)
      emit(c.conv, c.events, session_events, ttl,
           {'event', 'progress', 'conversion_id', c.id, 'stage', 'queued'})
      released = released + 1
      free = free - 1
    end
  end
  return released
end
