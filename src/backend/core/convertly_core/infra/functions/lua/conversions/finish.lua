-- Fail or cancel a conversion (`finalize`, its `done` event carrying the errors): 1, or 0 when
-- it may not. A worker needs the lease; without a worker ('', the API and the scheduler) any
-- conversion that is not finished yet may be finished, a queued one is also taken off its
-- pending list.
-- KEYS: the 8 KEYS of `finish_keys` (Python), indexed by the named map in ARGV[1]
-- ARGV: named KEYS map, conv id, status, worker or '', errors (JSON), now, expires_at, session TTL (ms),
--       required status or '' (finish only a conversion that is still in that status)
redis.register_function{function_name = 'finish', callback = function(KEYS, ARGV)
  local k = cjson.decode(ARGV[1])
  local status = redis.call('HGET', KEYS[k.conv], 'status')
  if ARGV[9] ~= '' and status ~= ARGV[9] then return 0 end
  if ARGV[4] == '' then
    if not is_active(status) then return 0 end
  elseif not holds(KEYS[k.conv], ARGV[4]) then
    return 0
  end
  local conv = {id = ARGV[2], key = KEYS[k.conv], pins = KEYS[k.pins],
                running = KEYS[k.running], pending = KEYS[k.pending],
                events = KEYS[k.conv_events], session_events = KEYS[k.session_events],
                index = KEYS[k.conv_index], active = KEYS[k.active]}
  finalize(conv, ARGV[3], ARGV[7], ARGV[8],
           {'errors', ARGV[5], 'finished_at', ARGV[6]}, {'errors', ARGV[5]})
  return 1
end}
