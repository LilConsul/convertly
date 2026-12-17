-- A function the scripts that check the active-conversions limit embed (the API's
-- create_conversion and create_batch, the scheduler's RELEASE_HELD): drop from the owner's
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
