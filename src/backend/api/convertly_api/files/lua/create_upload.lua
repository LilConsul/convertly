-- Create an upload record unless this session already has the same content.
-- files:hash expires with the file it points to, so a hit is always an unexpired file.
-- KEYS: files:hash, then the TAKE_FILE keys. ARGV: the TAKE_FILE arguments.
-- Runs after take_file_fn.lua (core).
local existing = redis.call('GET', KEYS[1])
if existing then return existing end
take_file(KEYS[2], KEYS[3], KEYS[4], KEYS[5], KEYS[6],
          ARGV[1], ARGV[2], ARGV[3], ARGV[4], ARGV[5], {unpack(ARGV, 6)})
redis.call('SET', KEYS[1], ARGV[1], 'PXAT', ARGV[3])
return ARGV[1]
