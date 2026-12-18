-- Create an upload record for a zip entry the unpacking worker extracted, under the id it derived
-- from the batch and the entry's index, and record in the batch how far it extracted, so whoever
-- ends the batch (a cancel, the scheduler's timeout, the worker) finds every file taken for it.
-- Returns 1 taken; 0 when `file:{id}` already exists (a redelivered job: nothing is done, nothing
-- is charged); -1 when the file would take the session past its storage quota
-- (`take_file_within_quota`); -2 when the batch no longer unpacks (cancelled, failed, gone):
-- nothing is taken, so nothing outlives it.
-- `extracted` never goes down: it is one past the highest entry index taken.
-- A refused file whose blob nothing references puts the blob on blobs:orphan.
-- KEYS: the 6 file KEYS of `take_file_args` (Python; quota:{owner} last), then batch:{id}
-- ARGV: the quota in bytes, the entry's index, then the file ARGV of `take_file_args`
-- Returns: 1 taken, 0 already exists, -1 over quota, -2 when the batch is no longer unpacking.
redis.register_function({
  function_name = "take_upload",
  callback = function(KEYS, ARGV)
    local batch_key = KEYS[7]
    if redis.call("HGET", batch_key, "status") ~= "unpacking" then
      orphan_unreferenced(KEYS[3], KEYS[5], ARGV[4], ARGV[6])
      return -2
    end
    if redis.call("EXISTS", KEYS[1]) == 1 then
      return 0
    end
    if
      not take_file_within_quota(
        ARGV[1],
        KEYS[1],
        KEYS[2],
        KEYS[3],
        KEYS[4],
        KEYS[5],
        KEYS[6],
        ARGV[3],
        ARGV[4],
        ARGV[5],
        ARGV[6],
        ARGV[7],
        { unpack(ARGV, 8) }
      )
    then
      return -1
    end
    local next_index = tonumber(ARGV[2]) + 1
    if next_index > (tonumber(redis.call("HGET", batch_key, "extracted")) or 0) then
      redis.call("HSET", batch_key, "extracted", next_index)
    end
    return 1
  end,
})
