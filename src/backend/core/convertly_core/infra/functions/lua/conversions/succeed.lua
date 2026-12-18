-- Store the result and finalize the conversion as `succeeded` (`finalize`, its `done` event
-- carrying the result's id): 1, or 0 when the worker no longer holds the lease (then nothing
-- changes, the result is not stored). The result counts against the owner's storage quota but
-- is never refused for it: the conversion is done, so it may take the session past the quota.
-- A conversion with a reuse key points reuse:{owner}:{reuse_key} at itself until it expires.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): conv {id, ...`conv_keys`}, file (see
--       `take_file_record`), worker, now, expires_at, ttl, report and the optional reuse key
-- Returns: 1 succeeded, 0 when the worker no longer holds the lease.
redis.register_function({
  function_name = "succeed",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    local conv = a.conv
    if not holds(conv.key, a.worker) then
      return 0
    end
    take_file_record(a.file)
    if a.report ~= "" then
      redis.call("HSET", conv.key, "report", a.report)
    end
    redis.call("HDEL", conv.key, "step")
    if a.reuse then
      redis.call("SET", a.reuse, conv.id, "PXAT", a.expires_at)
    end
    finalize(
      conv,
      "succeeded",
      a.expires_at,
      a.ttl,
      { "result_file", a.file.id, "finished_at", a.now, "percent", 100 },
      { "result_file", a.file.id }
    )
    return 1
  end,
})
