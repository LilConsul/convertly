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
redis.register_function{function_name = 'succeed', callback = function(KEYS, ARGV)
  local k = cjson.decode(ARGV[1])
  if not holds(KEYS[k.conv], ARGV[3]) then return 0 end
  local result = ARGV[9]
  take_file(KEYS[k.file], KEYS[k.files_owner], KEYS[k.blob], KEYS[k.files_expiry],
            KEYS[k.blobs_orphan], KEYS[k.quota],
            result, ARGV[10], ARGV[11], ARGV[12], ARGV[13],
            {unpack(ARGV, 14)})
  if ARGV[7] ~= '' then redis.call('HSET', KEYS[k.conv], 'report', ARGV[7]) end
  redis.call('HDEL', KEYS[k.conv], 'step')
  if ARGV[8] == '1' then redis.call('SET', KEYS[k.reuse], ARGV[2], 'PXAT', ARGV[5]) end
  local conv = {id = ARGV[2], key = KEYS[k.conv], pins = KEYS[k.pins], running = KEYS[k.running],
                events = KEYS[k.conv_events], session_events = KEYS[k.session_events],
                active = KEYS[k.active], index = KEYS[k.conv_index]}
  finalize(conv, 'succeeded', ARGV[5], ARGV[6],
           {'result_file', result, 'finished_at', ARGV[4], 'percent', 100},
           {'result_file', result})
  return 1
end}
