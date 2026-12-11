"""Streaming multipart uploads: never held in memory, hashed and size-checked on the way in.

FastAPI's ``UploadFile`` parses the whole body before the endpoint runs, so the size limit
could only be checked afterwards. Instead the endpoint reads ``request.stream()`` itself and
feeds it to `MultipartFileReader`, which hands back the bytes of the ``file`` part.
"""

import hashlib
import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import PurePath
from typing import TYPE_CHECKING, Final

from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import MultipartParser, parse_options_header

from convertly_api.common.errors import (
    DigestMismatchHttpError,
    InputTooLargeHttpError,
    MalformedBodyHttpError,
    MissingFilePartHttpError,
    StorageFullHttpError,
    StorageQuotaExceededHttpError,
    StorageUnavailableHttpError,
)
from convertly_api.files.digest import parse_content_digest
from convertly_api.files.service import in_storage
from convertly_core.settings import settings

if TYPE_CHECKING:
    from hashlib import _Hash as Hash
    from pathlib import Path

    from fastapi import Request

    from convertly_core.infra.storage import Storage

logger = logging.getLogger(__name__)

FILE_FIELD: Final = "file"
# Room for the multipart framing around the file when checking Content-Length up front.
MULTIPART_OVERHEAD: Final = 64 * 1024
MAX_NAME_LENGTH: Final = 255

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_RESERVED_CHARS = re.compile(r'[<>:"|?*]')
_WINDOWS_RESERVED = re.compile(r"^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$", re.IGNORECASE)


def sanitize_filename(raw: str) -> str:
    """A safe display name: no directories, control or reserved characters, or device names.

    The name is metadata only (shown, and used for the download's file name); files are
    stored under their hash, never under this name.
    """
    name = unicodedata.normalize("NFC", raw).replace("\\", "/").rsplit("/", 1)[-1]
    name = _CONTROL.sub("", name)
    name = _RESERVED_CHARS.sub("_", name).strip().lstrip(".").strip()
    if not name:
        return "file"
    if _WINDOWS_RESERVED.match(name):
        name = f"_{name}"
    if len(name) > MAX_NAME_LENGTH:
        stem, dot, suffix = name.rpartition(".")
        if dot and len(suffix) < 16:  # noqa: PLR2004 - keep a plausible extension
            name = f"{stem[: MAX_NAME_LENGTH - len(suffix) - 1]}.{suffix}"
        else:
            name = name[:MAX_NAME_LENGTH]
    return name


class MultipartFileReader:
    """Push parser for a ``multipart/form-data`` body: the bytes of its ``file`` part.

    Feed it the body chunk by chunk; each `feed` returns the file bytes found in that chunk.
    Only the first ``file`` part counts; other parts are skipped.
    """

    def __init__(self, content_type: str) -> None:
        kind, params = parse_options_header(content_type)
        boundary = params.get(b"boundary")
        if kind != b"multipart/form-data" or boundary is None:
            raise MalformedBodyHttpError(
                "The body must be `multipart/form-data` with a `file` part."
            )
        self.filename: str | None = None
        self.found = False
        self._in_file = False
        self._pieces: list[bytes] = []
        self._header_field = b""
        self._header_value = b""
        self._headers: dict[bytes, bytes] = {}
        self._parser = MultipartParser(
            boundary,
            {
                "on_part_begin": self._part_begin,
                "on_part_data": self._part_data,
                "on_part_end": self._part_end,
                "on_header_field": self._on_header_field,
                "on_header_value": self._on_header_value,
                "on_header_end": self._header_end,
                "on_headers_finished": self._headers_finished,
            },
        )

    def _part_begin(self) -> None:
        self._headers = {}

    def _on_header_field(self, data: bytes, start: int, end: int) -> None:
        self._header_field += data[start:end]

    def _on_header_value(self, data: bytes, start: int, end: int) -> None:
        self._header_value += data[start:end]

    def _header_end(self) -> None:
        self._headers[self._header_field.lower()] = self._header_value
        self._header_field = self._header_value = b""

    def _headers_finished(self) -> None:
        _, params = parse_options_header(self._headers.get(b"content-disposition", b""))
        name = params.get(b"name", b"").decode("utf-8", "replace")
        if name == FILE_FIELD:
            if self.found:
                return
            self._in_file = self.found = True
            self.filename = params.get(b"filename", b"").decode("utf-8", "replace")

    def _part_data(self, data: bytes, start: int, end: int) -> None:
        if self._in_file:
            self._pieces.append(data[start:end])

    def _part_end(self) -> None:
        self._in_file = False

    def feed(self, chunk: bytes) -> list[bytes]:
        """Parse `chunk`; return the pieces of the file part it contained."""
        try:
            self._parser.write(chunk)
        except MultipartParseError:
            raise MalformedBodyHttpError from None
        pieces, self._pieces = self._pieces, []
        return pieces

    def finish(self) -> None:
        """End of body: complain if there was no file part."""
        self._parser.finalize()
        if not self.found:
            raise MissingFilePartHttpError


@dataclass(frozen=True, slots=True)
class Upload:
    """A received upload, staged in storage and not yet saved as a blob."""

    staged: Path
    name: str
    size: int
    sha256: str


def check_declared_size(request: Request, limit: int) -> None:
    """Refuse a body whose ``Content-Length`` is already over the limit, before reading it."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit + MULTIPART_OVERHEAD:
        raise InputTooLargeHttpError(limit)


def check_quota(request: Request, used: int) -> None:
    """Refuse an upload that cannot fit in the session's storage quota, before reading it.

    The expected size is the ``Content-Length`` (with the same room for the multipart framing
    as `check_declared_size`), else `settings.max_upload_size`. `create_upload` checks again
    with the real size once the body is in.
    """
    declared = request.headers.get("content-length", "")
    if declared.isdigit():
        over = used + int(declared) > settings.session_storage_quota + MULTIPART_OVERHEAD
    else:
        over = used + settings.max_upload_size > settings.session_storage_quota
    if over:
        raise StorageQuotaExceededHttpError


async def check_free_space(request: Request, storage: Storage) -> None:
    """Refuse an upload that would leave the disk with less than `settings.min_free_space`.

    The expected size is the ``Content-Length``, else `settings.max_upload_size`. Checked before
    the body is read; nothing is cached, ``statvfs`` is cheap next to an upload.
    """
    declared = request.headers.get("content-length", "")
    expected = int(declared) if declared.isdigit() else settings.max_upload_size
    free = await in_storage(storage.free_space)
    if free - expected < settings.min_free_space:
        logger.warning("Refusing an upload: %d bytes free on the storage disk", free)
        raise StorageFullHttpError


async def _stream_file_part(
    request: Request, reader: MultipartFileReader, staged: Path, digest: Hash, limit: int
) -> int:
    """Write the file part to `staged`, updating `digest`; return its size."""
    import anyio

    size = 0
    async with await anyio.open_file(staged, "wb") as out:
        async for chunk in request.stream():
            for piece in reader.feed(chunk):
                size += len(piece)
                if size > limit:
                    raise InputTooLargeHttpError(limit)
                digest.update(piece)
                await out.write(piece)
        reader.finish()
    return size


def _check_digest(digest: Hash, expected: bytes | None) -> None:
    if expected is not None and digest.digest() != expected:
        raise DigestMismatchHttpError


async def receive_upload(
    request: Request,
    storage: Storage,
    limit: int,
    *,
    expected_sha256: bytes | None = None,
) -> Upload:
    """Stream the ``file`` part to a staged file, hashing and counting as it goes.

    With `expected_sha256` the file's digest must match it once the stream ends.

    Raises:
        BadRequestHttpError: ``400`` for a malformed body or no file part.
        DigestMismatchHttpError: ``400`` when the file does not match `expected_sha256`.
        InputTooLargeHttpError: ``413`` over `limit`.
        StorageUnavailableHttpError: ``503`` when staging fails (disk full, I/O error).
            The staged file is removed on any error.
    """
    import anyio

    reader = MultipartFileReader(request.headers.get("content-type", ""))
    digest = hashlib.sha256()
    staged = storage.temp_path()
    try:
        size = await _stream_file_part(request, reader, staged, digest, limit)
        _check_digest(digest, expected_sha256)
    except FileNotFoundError:
        await anyio.Path(staged).unlink(missing_ok=True)
        raise
    except OSError:
        await anyio.Path(staged).unlink(missing_ok=True)
        logger.exception("Staging an upload failed")
        raise StorageUnavailableHttpError from None
    except BaseException:
        await anyio.Path(staged).unlink(missing_ok=True)
        raise
    name = sanitize_filename(reader.filename or "")
    # Text formats are confirmed by extension, so the staged file keeps the name's suffix.
    named = staged.with_suffix(PurePath(name).suffix)
    try:
        await anyio.Path(staged).rename(named)
    except FileNotFoundError:
        raise
    except OSError:
        await anyio.Path(staged).unlink(missing_ok=True)
        logger.exception("Renaming a staged upload failed")
        raise StorageUnavailableHttpError from None
    return Upload(staged=named, name=name, size=size, sha256=digest.hexdigest())


async def receive_checked_upload(
    request: Request,
    storage: Storage,
    *,
    content_digest: str | None,
    used: int,
) -> Upload:
    """An upload route's whole intake: the headers are checked before a byte of the body is read.

    First refuses an upload that cannot fit next to the `used` bytes of the session's storage
    quota, then parses `content_digest` (``Content-Digest``), refuses a declared size over
    `settings.max_upload_size` and an upload that would leave the disk below
    `settings.min_free_space`, then `receive_upload` with that limit.

    Raises:
        StorageQuotaExceededHttpError: ``413`` when the upload cannot fit in the quota.
        InvalidDigestHttpError: ``400`` for a malformed ``Content-Digest``.
        StorageFullHttpError: ``503`` when the disk is too full for the upload.
        BadRequestHttpError, InputTooLargeHttpError, StorageUnavailableHttpError: as
            `receive_upload`.
    """
    check_quota(request, used)
    expected_sha256 = parse_content_digest(content_digest)
    check_declared_size(request, settings.max_upload_size)
    await check_free_space(request, storage)
    return await receive_upload(
        request,
        storage,
        settings.max_upload_size,
        expected_sha256=expected_sha256,
    )
