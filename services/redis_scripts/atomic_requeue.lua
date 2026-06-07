-- Atomic Redis Lua script to move a member from a delayed ZSET back to a list
-- KEYS[1] = delayed_zset_key
-- KEYS[2] = partition_list_key
-- ARGV[1] = member (serialized job payload)

if redis.call('zrem', KEYS[1], ARGV[1]) == 1 then
  redis.call('lpush', KEYS[2], ARGV[1])
  return 1
end
return 0
