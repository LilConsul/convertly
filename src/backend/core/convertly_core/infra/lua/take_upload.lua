-- Create an upload record for a file the service stored itself (a zip entry the worker
-- extracted), under an id it chose, unless that id exists: 1 taken, 0 when `file:{id}` already
-- exists (a redelivered job: nothing is done, nothing is charged), -1 when the file would take
-- the session past its storage quota (`take_file_within_quota`).
-- KEYS: the TAKE_FILE keys (quota:{owner} last).
-- ARGV: the quota in bytes, then the TAKE_FILE arguments.
-- Runs after take_file_fn.lua (core).
if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
if not take_file_within_quota(ARGV[1], KEYS[1], KEYS[2], KEYS[3], KEYS[4], KEYS[5], KEYS[6],
                              ARGV[2], ARGV[3], ARGV[4], ARGV[5], ARGV[6], {unpack(ARGV, 7)}) then
  return -1
end
return 1
