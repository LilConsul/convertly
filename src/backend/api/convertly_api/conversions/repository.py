"""Conversion records in Redis: ``conv:{id}``, its owner index and the source file's pins.

Key names come from `convertly_core.infra.keys` and the hash encoding from
`convertly_core.infra.records`, shared with the worker. Creating a conversion pins its source
file in the same Lua script, so Redis applies both at once.
"""

from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys
from convertly_core.infra.records import ConversionRecord

if TYPE_CHECKING:
    from redis.asyncio import Redis

# Pin an unexpired file of this owner to a new conversion and create the conversion:
# 1 created, 0 when the file is gone, expired or another session's.
# KEYS: file:{id}, file:{id}:pins, conv:{id}, convs:owner
# ARGV: owner, now, conversion id, created_at, then the conversion hash's field/value pairs.
_CREATE_CONVERSION: Final = """
local f = redis.call('HMGET', KEYS[1], 'owner', 'expires_at')
if f[1] ~= ARGV[1] or not f[2] or tonumber(f[2]) <= tonumber(ARGV[2]) then return 0 end
redis.call('SADD', KEYS[2], ARGV[3])
redis.call('HSET', KEYS[3], unpack(ARGV, 5))
redis.call('ZADD', KEYS[4], ARGV[4], ARGV[3])
return 1
"""


def _flatten(fields: dict[str, str]) -> list[str]:
    return [item for pair in fields.items() for item in pair]


async def create_conversion(redis: Redis, record: ConversionRecord, *, now: int) -> bool:
    """Pin the source file and store `record`; False when the source is gone or expired."""
    created = await redis.eval(
        _CREATE_CONVERSION,
        4,
        keys.file(record.source_file),
        keys.file_pins(record.source_file),
        keys.conv(record.id),
        keys.convs_owner(record.owner),
        record.owner,
        str(now),
        record.id,
        str(record.created_at),
        *_flatten(record.to_hash()),
    )
    return bool(created)


async def get_conversion(redis: Redis, conv_id: str, *, owner: str) -> ConversionRecord | None:
    """The owner's conversion, or None (also for another session's)."""
    fields = await redis.hgetall(keys.conv(conv_id))
    if not fields:
        return None
    record = ConversionRecord.from_hash(conv_id, {str(k): str(v) for k, v in fields.items()})
    return record if record.owner == owner else None


async def list_conversions(redis: Redis, *, owner: str, limit: int) -> list[ConversionRecord]:
    """The owner's newest conversions first, at most `limit`."""
    ids = [str(i) for i in await redis.zrevrange(keys.convs_owner(owner), 0, limit - 1)]
    async with redis.pipeline(transaction=False) as pipe:
        for conv_id in ids:
            pipe.hgetall(keys.conv(conv_id))
        rows = await pipe.execute()
    return [
        ConversionRecord.from_hash(conv_id, {str(k): str(v) for k, v in row.items()})
        for conv_id, row in zip(ids, rows, strict=True)
        if row
    ]
