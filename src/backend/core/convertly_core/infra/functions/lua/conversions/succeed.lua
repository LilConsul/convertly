-- Store the result and finalize the conversion as `succeeded` (`finalize`, its `done` event
-- carrying the result's id): 1, or 0 when the worker no longer holds the lease (then nothing
-- changes, the result is not stored). The result counts against the owner's storage quota but
-- is never refused for it: the conversion is done, so it may take the session past the quota.
-- A conversion with a reuse key points reuse:{owner}:{reuse_key} at itself until it expires.
-- KEYS: conv:{id}, the 6 file KEYS of `take_file_args` (Python), file:{source}:pins,
--       convs:running, conv:{id}:events, session:{owner}:events, convs:active:{owner},
--       convs:owner:{owner}, then reuse:{owner}:{reuse_key} when ARGV[7] is '1'
-- ARGV: conv id, worker, now, expires_at, session TTL (ms), the converter's report as JSON
--       ('' when it reported nothing: no `report` field is set), '1' with a reuse key or '',
--       then the file ARGV of `take_file_args` for the result
-- Returns: 1 succeeded, 0 when the worker no longer holds the lease.
redis.register_function({
  function_name = "succeed",
  callback = function(KEYS, ARGV)
    if not holds(KEYS[1], ARGV[2]) then
      return 0
    end
    local result = ARGV[8]
    take_file(
      KEYS[2],
      KEYS[3],
      KEYS[4],
      KEYS[5],
      KEYS[6],
      KEYS[7],
      result,
      ARGV[9],
      ARGV[10],
      ARGV[11],
      ARGV[12],
      { unpack(ARGV, 13) }
    )
    if ARGV[6] ~= "" then
      redis.call("HSET", KEYS[1], "report", ARGV[6])
    end
    redis.call("HDEL", KEYS[1], "step")
    if ARGV[7] == "1" then
      redis.call("SET", KEYS[14], ARGV[1], "PXAT", ARGV[4])
    end
    local conv = {
      id = ARGV[1],
      key = KEYS[1],
      pins = KEYS[8],
      running = KEYS[9],
      events = KEYS[10],
      session_events = KEYS[11],
      active = KEYS[12],
      index = KEYS[13],
    }
    finalize(
      conv,
      "succeeded",
      ARGV[4],
      ARGV[5],
      { "result_file", result, "finished_at", ARGV[3], "percent", 100 },
      { "result_file", result }
    )
    return 1
  end,
})
