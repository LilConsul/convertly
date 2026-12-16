-- Create an upload record for a file the service stored itself (a zip entry the worker
-- extracted), under an id it chose, unless that id exists: 1 taken, 0 when `file:{id}` already
-- exists (a redelivered job: nothing is done, nothing is charged), -1 when the file would take
-- the session past its storage quota. A refused file whose blob nothing else references (no
-- blob:{sha}) puts the blob on blobs:orphan, so the cleanup deletes its bytes.
-- KEYS: the TAKE_FILE keys (quota:{owner} last).
-- ARGV: the quota in bytes, then the TAKE_FILE arguments.
-- Runs after take_file_fn.lua (core).
if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
local used = tonumber(redis.call('HGET', KEYS[6], 'bytes')) or 0
if used + tonumber(ARGV[6]) > tonumber(ARGV[1]) then
  if redis.call('EXISTS', KEYS[3]) == 0 then redis.call('ZADD', KEYS[5], ARGV[3], ARGV[5]) end
  return -1
end
take_file(KEYS[1], KEYS[2], KEYS[3], KEYS[4], KEYS[5], KEYS[6],
          ARGV[2], ARGV[3], ARGV[4], ARGV[5], ARGV[6], {unpack(ARGV, 7)})
return 1
