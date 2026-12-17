-- A function the scripts that store a new batch embed (create_batch.lua, store_unpacking.lua):
-- count it among its owner's open (unfinished) batches and list it in the owner's index.
-- `open_batch` first drops the listed open batches that are gone or final, so a batch whose
-- finish was lost never blocks the session; then refuses (returns false, nothing written) once
-- the owner has `limit` open batches. Otherwise the batch joins `batches:open` and
-- `batches:open:{owner}` (which lives as long as the session) and `batches:owner:{owner}`, and
-- it returns true. An open batch must stay listed: a TTL an earlier batch's finish left on the
-- index is removed (the scheduler keeps it removed while any batch of the owner is open, and
-- sets it again at the end).
-- open: {all = batches:open, owner = batches:open:{owner}, index = batches:owner:{owner},
--        ttl = session TTL (ms)}
-- listed: list of {key = batch:{id}, id} per open batch of the owner, as the caller read them
-- batch: {id, created_at}
local function open_batch(open, listed, batch, limit)
  for _, other in ipairs(listed) do
    local status = redis.call('HGET', other.key, 'status')
    if status ~= 'unpacking' and status ~= 'in_progress' then
      redis.call('SREM', open.owner, other.id)
    end
  end
  if redis.call('SCARD', open.owner) >= limit then return false end
  redis.call('SADD', open.all, batch.id)
  redis.call('SADD', open.owner, batch.id)
  redis.call('PEXPIRE', open.owner, open.ttl)
  redis.call('ZADD', open.index, batch.created_at, batch.id)
  redis.call('PERSIST', open.index)
  return true
end

-- `open_batch_at` runs `open_batch` for the batch of ARGV[batch_arg] (a JSON object
-- {id, hash = {...}}) on the M open batches listed from KEYS[key_base + 1] (batch:{id} each)
-- and ARGV[arg_base + 1] (their ids), M being ARGV[count_arg].
local function open_batch_at(open, batch, limit, key_base, arg_base, count)
  local listed = {}
  for index = 1, count do
    listed[index] = {key = KEYS[key_base + index], id = ARGV[arg_base + index]}
  end
  return open_batch(open, listed, {id = batch.id, created_at = batch.hash.created_at}, limit)
end
