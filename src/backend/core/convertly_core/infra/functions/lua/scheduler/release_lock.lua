-- DEL only if the lock still belongs to the caller (KEYS[1] lock, ARGV[1] holder).
-- allow-oom: it only deletes, expires or moves keys, so it runs when Redis is out of memory
-- (maxmemory with noeviction refuses every other function before it starts).
redis.register_function{function_name = 'release_lock', callback = function(KEYS, ARGV)
  if redis.call('GET', KEYS[1]) == ARGV[1] then
      return redis.call('DEL', KEYS[1])
  end
  return 0
end, flags = {'allow-oom'}}
