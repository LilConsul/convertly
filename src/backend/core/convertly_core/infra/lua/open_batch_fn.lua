-- A function the scripts that create a batch embed (create_batch.lua, the API's
-- create_unpacking.lua): count a batch among its owner's open (unfinished) batches.
-- `open_batch` first drops the listed open batches that are gone or final, so a batch whose
-- finish was lost never blocks the session; then, when `limit` is given, refuses (returns false,
-- nothing written) once the owner has `limit` open batches. Otherwise the batch joins
-- `batches:open` and `batches:open:{owner}` (which lives as long as the session) and it returns
-- true.
-- open: {all = batches:open, owner = batches:open:{owner}, ttl = session TTL (ms)}
-- listed: list of {key = batch:{id}, id} per open batch of the owner, as the caller read them
-- limit: the open-batches limit, or nil to skip the check (a batch already counted)
local function open_batch(open, listed, batch_id, limit)
  for _, batch in ipairs(listed) do
    local status = redis.call('HGET', batch.key, 'status')
    if status ~= 'unpacking' and status ~= 'in_progress' then
      redis.call('SREM', open.owner, batch.id)
    end
  end
  if limit and redis.call('SCARD', open.owner) >= limit then return false end
  redis.call('SADD', open.all, batch_id)
  redis.call('SADD', open.owner, batch_id)
  redis.call('PEXPIRE', open.owner, open.ttl)
  return true
end
