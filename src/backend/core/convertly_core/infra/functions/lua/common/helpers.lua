-- Helpers for any key. The loader (convertly_core.infra.functions.loader) joins the helpers of
-- every group first, in the order of GROUPS (common, events, files, conversions, batches), then
-- every function file, so a helper is declared once, after the helpers it calls. A helper that
-- reads a function's KEYS and ARGV in another function's layout is passed them: they are the
-- callback's parameters.

-- Resolve a nested key-index tree (made alongside KEYS by Python) into the matching tree of
-- actual key names. Numeric leaves are 1-based KEYS indexes; arrays stay arrays.
local function named_keys(KEYS, encoded)
  local function resolve(node)
    if type(node) == "number" then
      return KEYS[node]
    end
    local resolved = {}
    for name, child in pairs(node) do
      resolved[name] = resolve(child)
    end
    return resolved
  end
  return resolve(cjson.decode(encoded))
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
    flat[#flat + 1] = field
    flat[#flat + 1] = value
  end
  if #flat > 0 then
    redis.call("HSET", key, unpack(flat))
  end
end
