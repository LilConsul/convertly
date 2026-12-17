-- Take a file reference. It never touches files:hash (upload dedupe belongs to the API).
-- KEYS: file:{id}, files:owner:{owner}, blob:{sha}, files:expiry, blobs:orphan, quota:{owner}
-- ARGV: id, created_at, expires_at, sha256, size, then the file hash's field/value pairs.
redis.register_function{function_name = 'take_file', callback = function(KEYS, ARGV)
  take_file(KEYS[1], KEYS[2], KEYS[3], KEYS[4], KEYS[5], KEYS[6],
            ARGV[1], ARGV[2], ARGV[3], ARGV[4], ARGV[5], {unpack(ARGV, 6)})
  return 1
end}
