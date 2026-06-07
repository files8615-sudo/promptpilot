-- Redis Lua Script for Atomic Budget Gating
-- KEYS[1] = org_spend_key
-- ARGV[1] = estimated_cost
-- ARGV[2] = hard_stop_cap
-- 
-- Returns:
-- 1 if allowed
-- 0 if blocked (cap exceeded)

local current_spend = tonumber(redis.call('GET', KEYS[1]) or '0')
local estimated = tonumber(ARGV[1])
local cap = tonumber(ARGV[2])

if current_spend + estimated > cap then
    return {0, tostring(current_spend)}
else
    local new_spend = redis.call('INCRBYFLOAT', KEYS[1], estimated)
    return {1, tostring(new_spend)}
end
