-- Helpers for any key. The loader (convertly_core.infra.functions.loader) joins the helpers of
-- every group first, in the order of GROUPS (common, events, files, conversions, batches), then
-- every function file, so a helper is declared once, after the helpers it calls. A helper that
-- reads a function's KEYS and ARGV in another function's layout is passed them: they are the
-- callback's parameters.

-- Resolve one named argument tree packed by Python: every `{"$key": n}` leaf becomes KEYS[n],
-- and the rest remains data. Python builds keys and data in the same node.
local function args(KEYS, ARGV)
  local function resolve(node)
    if type(node) ~= "table" then
      return node
    end
    if node["$key"] then
      return KEYS[node["$key"]]
    end
    local resolved = {}
    for name, child in pairs(node) do
      resolved[name] = resolve(child)
    end
    return resolved
  end
  return resolve(cjson.decode(ARGV[1]))
end

-- `expire_not_before` sets `key` to expire at `at` (epoch ms) unless it already lives longer:
-- plainly when it has no expiry (GT never sets a TTL on a key without one), with GT otherwise,
-- so it never shortens. For keys that must live at least until a time: an owner's index, a
-- batch's keys, a storage quota.
local function expire_not_before(key, at)
  if redis.call("PTTL", key) < 0 then
    redis.call("PEXPIREAT", key, at)
  else
    redis.call("PEXPIREAT", key, at, "GT")
  end
end

-- `set_fields` writes every field of `fields` (a table, such as a decoded JSON object) to the
-- hash `key` in one HSET.
local function set_fields(key, fields)
  local flat = {}
  for field, value in pairs(fields) do
    if type(field) ~= "string" or (type(value) ~= "string" and type(value) ~= "number") then
      error("bad set_fields argument")
    end
    flat[#flat + 1] = field
    flat[#flat + 1] = value
  end
  if #flat > 0 then
    redis.call("HSET", key, unpack(flat))
  end
end

-- Metrics (`convertly_core.infra.metrics`): hashes `metrics:{name}` whose fields join label
-- values with "|". `count` adds one to `field`.
local function count(key, field)
  redis.call("HINCRBY", key, field, 1)
end

-- `observe` adds a sample of `ms` milliseconds to the histogram fields starting `prefix` in
-- `key`: one to the first bucket whose bound (`buckets`, ascending, as strings) is at least
-- `ms`, else to "inf", and `ms` to the "sum". Buckets are not cumulative; the reader sums them.
local function observe(key, prefix, buckets, ms)
  ms = math.max(0, math.floor(tonumber(ms)))
  local bucket = "inf"
  for _, bound in ipairs(buckets) do
    if ms <= tonumber(bound) then
      bucket = bound
      break
    end
  end
  redis.call("HINCRBY", key, prefix .. "|" .. bucket, 1)
  redis.call("HINCRBY", key, prefix .. "|sum", ms)
end

-- `ewma` moves the moving average in `field` of `key` towards a sample of `ms` by `weight`
-- (the first sample sets it), kept as whole milliseconds.
local function ewma(key, field, ms, weight)
  local sample = math.max(0, tonumber(ms))
  local previous = tonumber(redis.call("HGET", key, field) or "")
  local value = sample
  if previous then
    value = previous + tonumber(weight) * (sample - previous)
  end
  redis.call("HSET", key, field, math.floor(value + 0.5))
end
