-- Store the result and finalize the conversion as `succeeded` (`finalize`, its `done` event
-- carrying the result's id): 1, or 0 when the worker no longer holds the lease (then nothing
-- changes, the result is not stored). The result counts against the owner's storage quota but
-- is never refused for it: the conversion is done, so it may take the session past the quota.
-- A conversion with a reuse key points reuse:{owner}:{reuse_key} at itself until it expires.
-- KEYS: the named key tree in ARGV[1]: `conv` (`conv_keys`), `file` (`take_file_keys`), and
--       `reuse` when present
-- ARGV: named KEYS tree, conv id, worker, now, expires_at, session TTL (ms), the converter's
--       report as JSON ('' when it reported nothing), then the file ARGV of `take_file_args`
-- Returns: 1 succeeded, 0 when the worker no longer holds the lease.
redis.register_function({
  function_name = "succeed",
  callback = function(KEYS, ARGV)
    local k = named_keys(KEYS, ARGV[1])
    local conv = k.conv
    conv.id = ARGV[2]
    if not holds(conv.key, ARGV[3]) then
      return 0
    end
    local result = ARGV[8]
    take_file(
      k.file.file,
      k.file.files_owner,
      k.file.blob,
      k.file.files_expiry,
      k.file.blobs_orphan,
      k.file.quota,
      result,
      ARGV[9],
      ARGV[10],
      ARGV[11],
      ARGV[12],
      { unpack(ARGV, 13) }
    )
    if ARGV[7] ~= "" then
      redis.call("HSET", conv.key, "report", ARGV[7])
    end
    redis.call("HDEL", conv.key, "step")
    if k.reuse then
      redis.call("SET", k.reuse, ARGV[2], "PXAT", ARGV[5])
    end
    finalize(
      conv,
      "succeeded",
      ARGV[5],
      ARGV[6],
      { "result_file", result, "finished_at", ARGV[4], "percent", 100 },
      { "result_file", result }
    )
    return 1
  end,
})
