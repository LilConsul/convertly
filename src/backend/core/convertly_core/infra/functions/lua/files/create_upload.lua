-- Create an upload record unless this session already has the same content: the new file's id,
-- the existing file's id, or -1 when the upload would take the session past its storage quota
-- (`take_file_within_quota`). files:hash expires with the file it points to, so a hit is always
-- an unexpired file; a hit adds nothing, so it passes whatever the quota.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): limit (the quota in bytes), hash (files:hash) and file
--       (see `take_file_node`, Python)
-- Returns: the created or existing file id, or -1 when over quota.
redis.register_function({
  function_name = "create_upload",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local existing = redis.call("GET", a.hash)
    if existing then
      return existing
    end
    if not take_file_within_quota(a.file, a.limit) then
      return -1
    end
    redis.call("SET", a.hash, a.file.id, "PXAT", a.file.expires_at)
    return a.file.id
  end,
})
