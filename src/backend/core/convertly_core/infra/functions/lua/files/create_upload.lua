-- Create an upload record unless this session already has the same content: the new file's id,
-- the existing file's id, or -1 when the upload would take the session past its storage quota
-- (`take_file_within_quota`). files:hash expires with the file it points to, so a hit is always
-- an unexpired file; a hit adds nothing, so it passes whatever the quota.
-- KEYS: files:hash, then the 6 file KEYS of `take_file_args` (Python; quota:{owner} last).
-- ARGV: the quota in bytes, then the file ARGV of `take_file_args`.
-- Returns: the created or existing file id, or -1 when over quota.
redis.register_function({
  function_name = "create_upload",
  callback = function(KEYS, ARGV)
    local existing = redis.call("GET", KEYS[1])
    if existing then
      return existing
    end
    if
      not take_file_within_quota(
        ARGV[1],
        KEYS[2],
        KEYS[3],
        KEYS[4],
        KEYS[5],
        KEYS[6],
        KEYS[7],
        ARGV[2],
        ARGV[3],
        ARGV[4],
        ARGV[5],
        ARGV[6],
        { unpack(ARGV, 7) }
      )
    then
      return -1
    end
    redis.call("SET", KEYS[1], ARGV[2], "PXAT", ARGV[4])
    return ARGV[2]
  end,
})
