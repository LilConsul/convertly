-- Create an upload record for a zip entry the unpacking worker extracted, under the id it derived
-- from the batch and the entry's index, and record in the batch how far it extracted, so whoever
-- ends the batch (a cancel, the scheduler's timeout, the worker) finds every file taken for it.
-- Returns 1 taken; 0 when `file:{id}` already exists (a redelivered job: nothing is done, nothing
-- is charged); -1 when the file would take the session past its storage quota
-- (`take_file_within_quota`); -2 when the batch no longer unpacks (cancelled, failed, gone):
-- nothing is taken, so nothing outlives it.
-- `extracted` never goes down: it is one past the highest entry index taken.
-- A refused file whose blob nothing references puts the blob on blobs:orphan.
-- KEYS: the keys of the argument tree, in the order `pack` met them
-- ARGV: one JSON argument tree (`args`): limit (the quota in bytes), index (the entry's), batch
--       (batch:{id}) and file (see `take_file_node`, Python)
-- Returns: 1 taken, 0 already exists, -1 over quota, -2 when the batch is no longer unpacking.
redis.register_function({
  function_name = "take_upload",
  callback = function(KEYS, ARGV)
    local a = args(KEYS, ARGV)
    if redis.call("HGET", a.batch, "status") ~= "unpacking" then
      orphan_unreferenced(a.file)
      return -2
    end
    if redis.call("EXISTS", a.file.file) == 1 then
      return 0
    end
    if not take_file_within_quota(a.file, a.limit) then
      return -1
    end
    local next_index = tonumber(a.index) + 1
    if next_index > (tonumber(redis.call("HGET", a.batch, "extracted")) or 0) then
      redis.call("HSET", a.batch, "extracted", next_index)
    end
    return 1
  end,
})
