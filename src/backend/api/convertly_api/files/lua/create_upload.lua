-- Create an upload record unless this session already has the same content: the new file's id,
-- the existing file's id, or -1 when the upload would take the session past its storage quota.
-- files:hash expires with the file it points to, so a hit is always an unexpired file; a hit
-- adds nothing, so it passes whatever the quota. A refused upload whose blob nothing else
-- references (no blob:{sha}) puts the blob on blobs:orphan, so the cleanup deletes its bytes.
-- KEYS: files:hash, then the TAKE_FILE keys (quota:{owner} last).
-- ARGV: the quota in bytes, then the TAKE_FILE arguments.
-- Runs after take_file_fn.lua (core).
local existing = redis.call('GET', KEYS[1])
if existing then return existing end
local used = tonumber(redis.call('HGET', KEYS[7], 'bytes')) or 0
if used + tonumber(ARGV[6]) > tonumber(ARGV[1]) then
  if redis.call('EXISTS', KEYS[4]) == 0 then redis.call('ZADD', KEYS[6], ARGV[3], ARGV[5]) end
  return -1
end
take_file(KEYS[2], KEYS[3], KEYS[4], KEYS[5], KEYS[6], KEYS[7],
          ARGV[2], ARGV[3], ARGV[4], ARGV[5], ARGV[6], {unpack(ARGV, 7)})
redis.call('SET', KEYS[1], ARGV[2], 'PXAT', ARGV[4])
return ARGV[2]
