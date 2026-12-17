"""Submitting conversions and reading them back. The API never converts: it queues the id."""

import hashlib
import hmac
import json
import re
from functools import partial
from typing import TYPE_CHECKING, Final

from convertly_api.common.errors import (
    ActiveConversionsLimitHttpError,
    BatchNotSupportedHttpError,
    ErrorTargetOut,
    IdempotencyKeyReusedHttpError,
    InvalidFieldHttpError,
    MissingToolHttpError,
    NotFoundHttpError,
    RequestInProgressHttpError,
    UnsupportedHttpError,
)
from convertly_api.common.pagination import PageStart, Window, walk_index
from convertly_api.conversions import repository
from convertly_api.files import repository as files
from convertly_core import UnsupportedConversionError, validate_conversion
from convertly_core.engine.batch import PairPlan
from convertly_core.framework import registry
from convertly_core.infra import keys
from convertly_core.infra.items import plan_item, worker_converters
from convertly_core.infra.logs import request_id
from convertly_core.infra.records import (
    ConversionRecord,
    now_ms,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from pydantic import BaseModel, JsonValue
    from redis.asyncio import Redis

    from convertly_api.conversions.schemas import ConversionIn, ConversionListQuery
    from convertly_api.sessions.service import Session
    from convertly_core.engine.conversion import CheckedConversion

# How long a claimed Idempotency-Key stays `processing` before a retry may claim it again: a
# request killed between claim and complete blocks retries this long, not a whole TTL.
IDEMPOTENCY_CLAIM_SECONDS: Final = 60
_KEY_PATTERN: Final = re.compile(r"[\x20-\x7e]{1,255}")


def _check(source_format: str, target: str, options: dict[str, JsonValue]) -> CheckedConversion:
    """Validate target and options without checking tools on the API container."""
    try:
        return validate_conversion(source_format, target, options, check_requirements=False)
    except UnsupportedConversionError as exc:
        raise UnsupportedHttpError.of(exc) from None


def _valid_key(key: str) -> str:
    if not _KEY_PATTERN.fullmatch(key):
        raise InvalidFieldHttpError(
            "Idempotency-Key must be 1 to 255 printable ASCII characters.",
            target=ErrorTargetOut(type="header", name="Idempotency-Key"),
        )
    return key


def _request_hash(body: BaseModel, *, has_secrets: bool) -> str:
    canonical = json.dumps(body.model_dump(), sort_keys=True, separators=(",", ":"))
    if has_secrets:
        key = hmac.digest(
            settings.session_secret.get_secret_value().encode(), b"conversion-idempotency", "sha256"
        )
        return hmac.digest(key, canonical.encode(), "sha256").hex()
    return hashlib.sha256(canonical.encode()).hexdigest()


async def submit(
    redis: Redis,
    body: ConversionIn,
    *,
    owner: str,
    idempotency_key: str | None = None,
) -> ConversionRecord:
    """Validate, pin the source file, store the conversion and queue it for the scheduler.

    With an `idempotency_key`, a retry of the same request returns the original conversion;
    the same key with another body is ``409``, and so is the key while its first request runs.
    """
    return await idempotent(
        redis,
        owner,
        idempotency_key,
        body,
        create=partial(_create, redis, body, owner=owner),
        load=partial(repository.get_conversion, redis, owner=owner),
        ident=lambda record: record.id,
        namespace="conversion",
        has_secrets=bool(body.options and body.options.keys() & registry.secret_input_names()),
    )


async def idempotent[T](  # noqa: PLR0913 - keyword-only: how to create, find and name a T
    redis: Redis,
    owner: str,
    idempotency_key: str | None,
    body: BaseModel,
    *,
    create: Callable[[], Awaitable[T]],
    load: Callable[[str], Awaitable[T | None]],
    ident: Callable[[T], str],
    namespace: str,
    has_secrets: bool,
) -> T:
    """`create` once per `Idempotency-Key`: a retry with the same key and body gets the first T.

    The same key with another body is ``409``, and so is the key while its first request runs.
    `load` finds the T a finished request made by its id (`ident`); when it is gone, the request
    runs again. `namespace` (``conversion``, ``batch``) keeps each resource's keys apart: the
    same key on a conversion and on a batch are two keys, whatever characters it has.
    """
    if idempotency_key is None:
        return await create()
    key = f"{namespace}:{_valid_key(idempotency_key)}"
    body_hash = _request_hash(body, has_secrets=has_secrets)
    while True:
        outcome, made_id = await repository.claim_idempotency(
            redis, owner, key, body_hash, ttl_ms=IDEMPOTENCY_CLAIM_SECONDS * 1000
        )
        match outcome:
            case "reused":
                raise IdempotencyKeyReusedHttpError
            case "in_progress":
                raise RequestInProgressHttpError
            case "done":
                original = await load(made_id or "")
                if original is not None:
                    return original
                await repository.release_idempotency(redis, owner, key)  # it expired: go again
            case "new":
                return await _create_claimed(redis, owner, key, create, ident)


async def _create_claimed[T](
    redis: Redis,
    owner: str,
    key: str,
    create: Callable[[], Awaitable[T]],
    ident: Callable[[T], str],
) -> T:
    """Create for a claimed key; any failure frees the key for a retry."""
    try:
        made = await create()
        await repository.complete_idempotency(
            redis, owner, key, ident(made), ttl_ms=settings.idempotency_ttl_seconds * 1000
        )
    except BaseException:
        await repository.release_idempotency(redis, owner, key)
        raise
    return made


async def _create(redis: Redis, body: ConversionIn, *, owner: str) -> ConversionRecord:
    """Validate, pin the source file, store the conversion and queue it."""
    if len(body.targets) > 1:
        raise BatchNotSupportedHttpError
    now = now_ms()
    source = await files.get_file(redis, body.file_id, owner=owner, now=now)
    if source is None:
        raise NotFoundHttpError("File")
    checked = _check(source.format, body.targets[0], body.options)
    secret_names = registry.find(source.format, checked.target).secret_input_names()
    options = {name: value for name, value in body.options.items() if name not in secret_names}
    item = PairPlan(checked.target, checked.converter, checked.queue, options, checked.secrets)
    planned = await plan_item(
        redis,
        source,
        item,
        owner=owner,
        now=now,
        capable=await worker_converters(redis),
        request_id=request_id.get(),
    )
    if planned is None:
        raise MissingToolHttpError(item.converter)
    if planned.reused:
        return planned.record
    record = planned.record
    match await repository.create_conversion(
        redis,
        record,
        now=now,
        limit=settings.max_active_conversions,
    ):
        case repository.CreateOutcome.CREATED:
            return record
        case repository.CreateOutcome.TOO_MANY_ACTIVE:
            raise ActiveConversionsLimitHttpError
        case _:
            raise NotFoundHttpError("File")


async def owned_conversion(
    redis: Redis, conversion_id: str, session: Session | None
) -> ConversionRecord:
    """The session's conversion; ``404`` for anything else, another session's included."""
    if session is None:
        raise NotFoundHttpError("Conversion")
    record = await repository.get_conversion(redis, conversion_id, owner=session.owner)
    if record is None:
        raise NotFoundHttpError("Conversion")
    return record


async def list_owned(
    redis: Redis, session: Session | None, query: ConversionListQuery
) -> Window[ConversionRecord]:
    """A page of the session's conversions and where its neighbours start.

    Empty without a session. The ``start`` token is checked either way (the filters were when
    the query was parsed).
    """
    start = None if query.start is None else PageStart.decode(query.start)
    if session is None:
        return Window(items=[], next=None, prev=None)
    return await walk_index(
        redis,
        keys.convs_owner(session.owner),
        start=start,
        limit=query.limit,
        load=partial(repository.load_conversions, redis),
        keep=query.matches,
    )


async def cancel(
    redis: Redis, conversion_id: str, session: Session | None
) -> tuple[ConversionRecord, bool]:
    """Cancel the session's conversion; return it and whether its worker has yet to stop it.

    A queued conversion is cancelled at once. A running one gets a cancel request, which its
    worker acts on within ``CANCEL_POLL_SECONDS`` (then the flag is True). A finished one is
    left as it is, its result included. Another session's conversion is ``404``.
    """
    record = await owned_conversion(redis, conversion_id, session)
    outcome = await repository.cancel_conversion(redis, record, now=now_ms())
    if outcome == "":
        raise NotFoundHttpError("Conversion")  # it expired in the meantime
    current = await owned_conversion(redis, conversion_id, session)
    return current, outcome == "requested"
