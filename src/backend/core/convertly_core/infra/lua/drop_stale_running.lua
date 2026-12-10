-- Drop a convs:running entry whose conversion is not running (finished, requeued or gone):
-- 1 dropped, 0 kept. Checked here, not by the caller, so a START in between keeps its entry.
-- KEYS: conv:{id}, convs:running   ARGV: conv id
if redis.call('HGET', KEYS[1], 'status') == 'in_progress' then return 0 end
redis.call('ZREM', KEYS[2], ARGV[1])
return 1
