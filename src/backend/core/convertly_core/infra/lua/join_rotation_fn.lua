-- A function the scripts that queue a conversion embed (the API's submit, REQUEUE): put
-- the session on the round-robin list unless it is already there (each session once).
local function join_rotation(sessions_key, owner)
  if not redis.call('LPOS', sessions_key, owner) then redis.call('RPUSH', sessions_key, owner) end
end
