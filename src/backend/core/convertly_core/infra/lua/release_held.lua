-- Release held items of one batch into the owner's free active slots (see release_held_fn.lua);
-- returns the number released. The scheduler's batches job runs it every tick.
-- KEYS: convs:active:{owner}, batch:{id}:held, session:{owner}:events, then conv:{member} of each
--       listed active member, then per candidate: conv:{id}, conv:{id}:events,
--       pending:{queue}:{owner}, pending:{queue}:sessions
-- ARGV: owner, the active-conversions limit, session TTL (ms), the number n of listed members,
--       the n member ids, then the candidate ids (in the order of their KEYS)
-- Runs after join_rotation_fn.lua, emit_fn.lua and release_held_fn.lua.
local n = tonumber(ARGV[4])
local members = {}
for i = 1, n do members[i] = {key = KEYS[3 + i], id = ARGV[4 + i]} end
local candidates = {}
local first = 4 + n
for i = 1, #ARGV - 4 - n do
  local k = first + (i - 1) * 4
  candidates[i] = {id = ARGV[4 + n + i], conv = KEYS[k], events = KEYS[k + 1],
                   pending = KEYS[k + 2], sessions = KEYS[k + 3]}
end
return release_held(ARGV[1], KEYS[1], KEYS[2], KEYS[3], ARGV[2], ARGV[3], members, candidates)
