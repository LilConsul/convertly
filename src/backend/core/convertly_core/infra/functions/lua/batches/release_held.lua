-- Release held items of one batch into the owner's free active slots (see `release_held`);
-- returns the number released. The scheduler's batches job runs it every tick.
-- KEYS and ARGV: the named-key map is ARGV[1]; the remaining layout starts at ARGV[2].
redis.register_function{function_name = 'release_held', callback = function(KEYS, ARGV)
  local k = cjson.decode(ARGV[1])
  local member_count = tonumber(ARGV[6])
  local members = {}
  for index = 1, member_count do
    members[index] = {key = KEYS[k['active_' .. index]], id = ARGV[6 + index]}
  end
  local candidates = {}
  local first_arg = 6 + member_count
  for index = 1, #ARGV - first_arg do
    candidates[index] = {
      id = ARGV[first_arg + index],
      conv = KEYS[k['conv_' .. index]],
      events = KEYS[k['conv_events_' .. index]],
      pending = KEYS[k['pending_' .. index]],
      sessions = KEYS[k['pending_sessions_' .. index]],
    }
  end
  return release_held({
    owner = ARGV[2], limit = ARGV[3], ttl = ARGV[4], now = ARGV[5],
    active = KEYS[k.active], list = KEYS[k.held],
    session_events = KEYS[k.session_events], batch = KEYS[k.batch],
  }, members, candidates)
end}
