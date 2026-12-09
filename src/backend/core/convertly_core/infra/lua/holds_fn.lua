-- A function the conversion scripts embed: whether `worker` holds the lease ('' skips the
-- worker check, for the API and the scheduler).
local function holds(conv_key, worker)
  if redis.call('HGET', conv_key, 'status') ~= 'in_progress' then return false end
  return worker == '' or redis.call('HGET', conv_key, 'worker') == worker
end
