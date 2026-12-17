-- A function the batch scripts embed: `live_file` is true when file:{id} (`file_key`) is
-- `owner`'s and unexpired at `now`.
local function live_file(file_key, owner, now)
  local file = redis.call('HMGET', file_key, 'owner', 'expires_at')
  return file[1] == owner and file[2] and tonumber(file[2]) > now
end
