"""Streaming multipart uploads: never held in memory, hashed and size-checked on the way in.

FastAPI's ``UploadFile`` parses the whole body before the endpoint runs, so the size limit
could only be checked afterwards. Instead the endpoint reads ``request.stream()`` itself and
feeds it to `MultipartFileReader`, which hands back the bytes of the ``file`` part and
collects the small text parts a route asks for.
"""

import hashlib
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import TYPE_CHECKING, Final

from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import MultipartParser, parse_options_header

from convertly_api.common.errors import (
    DigestMismatchHttpError,
    InputTooLargeHttpError,
    MalformedBodyHttpError,
    MissingFilePartHttpError,
    StorageUnavailableHttpError,
)
from convertly_api.files.digest import parse_content_digest
from convertly_core.settings import settings

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from hashlib import _Hash as Hash
    from pathlib import Path

    from fastapi import Request

    from convertly_core.infra.storage import Storage

logger = logging.getLogger(__name__)

FILE_FIELD: Final = "file"
# Room for the multipart framing around the file when checking Content-Length up front.
MULTIPART_OVERHEAD: Final = 64 * 1024
MAX_NAME_LENGTH: Final = 255
# The most bytes the collected text parts (`targets`, `options`) may have, all together.
TEXT_PART_LIMIT: Final = 64 * 1024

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
    """Push parser for a ``multipart/form-data`` body: the ``file`` part plus small text parts.

    Feed it the body chunk by chunk; each `feed` returns the file bytes found in that chunk.
    Only the first ``file`` part counts. Text parts named in `fields` are collected into
    `fields` (at most `TEXT_PART_LIMIT` bytes all together), in the order they come; other parts are
    skipped. `before_file` is called once, when the ``file`` part starts, with the fields
    collected so far, so it can refuse the body before the file is read.
    """

    def __init__(
        self,
        content_type: str,
        *,
        fields: frozenset[str] = frozenset(),
        before_file: Callable[[Mapping[str, list[str]]], None] | None = None,
    ) -> None:
        kind, params = parse_options_header(content_type)
        boundary = params.get(b"boundary")
        if kind != b"multipart/form-data" or boundary is None:
            raise MalformedBodyHttpError(
                "The body must be `multipart/form-data` with a `file` part."
            )
        self.filename: str | None = None
        self.found = False
        self.fields: dict[str, list[str]] = {}
        self._wanted = fields
        self._before_file = before_file
        self._in_file = False
        self._text_name: str | None = None
        self._text = bytearray()
        self._text_total = 0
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
            if self._before_file is not None:
                self._before_file(self.fields)
            self._in_file = self.found = True
            self.filename = params.get(b"filename", b"").decode("utf-8", "replace")
        elif name in self._wanted:
            self._text_name = name
            self._text.clear()

    def _part_data(self, data: bytes, start: int, end: int) -> None:
        if self._in_file:
            self._pieces.append(data[start:end])
        elif self._text_name is not None:
            self._text += data[start:end]
            self._text_total += end - start
            if self._text_total > TEXT_PART_LIMIT:
                raise MalformedBodyHttpError(
                    f"The text parts are over {TEXT_PART_LIMIT // 1024} KiB together."
                )

    def _part_end(self) -> None:
        if self._text_name is not None:
            try:
                value = self._text.decode()
            except UnicodeDecodeError:
                raise MalformedBodyHttpError(
                    f"The `{self._text_name}` part is not UTF-8 text."
                ) from None
            self.fields.setdefault(self._text_name, []).append(value)
        self._in_file = False
        self._text_name = None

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
    # The text parts the route asked for, by name; empty for `POST /files`.
    fields: Mapping[str, list[str]] = field(default_factory=dict)


def check_declared_size(request: Request, limit: int) -> None:
    """Refuse a body whose ``Content-Length`` is already over the limit, before reading it."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit + MULTIPART_OVERHEAD:
        raise InputTooLargeHttpError(limit)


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


async def receive_upload(  # noqa: PLR0913 - the request plus the reader's options
    request: Request,
    storage: Storage,
    limit: int,
    *,
    expected_sha256: bytes | None = None,
    fields: frozenset[str] = frozenset(),
    before_file: Callable[[Mapping[str, list[str]]], None] | None = None,
) -> Upload:
    """Stream the ``file`` part to a staged file, hashing and counting as it goes.

    With `expected_sha256` the file's digest must match it once the stream ends. The text
    parts named in `fields` come back on `Upload.fields`; `before_file` sees those sent before
    the file and may refuse the body (see `MultipartFileReader`).

    Raises:
        BadRequestHttpError: ``400`` for a malformed body or no file part.
        DigestMismatchHttpError: ``400`` when the file does not match `expected_sha256`.
        InputTooLargeHttpError: ``413`` over `limit`.
        StorageUnavailableHttpError: ``503`` when staging fails (disk full, I/O error).
            The staged file is removed on any error.
    """
    import anyio

    reader = MultipartFileReader(
        request.headers.get("content-type", ""), fields=fields, before_file=before_file
    )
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
    return Upload(
        staged=named, name=name, size=size, sha256=digest.hexdigest(), fields=reader.fields
    )


async def receive_checked_upload(
    request: Request,
    storage: Storage,
    *,
    content_digest: str | None,
    fields: frozenset[str] = frozenset(),
    before_file: Callable[[Mapping[str, list[str]]], None] | None = None,
) -> Upload:
    """An upload route's whole intake: the headers are checked before a byte of the body is read.

    Parses `content_digest` (``Content-Digest``), refuses a declared size over
    `settings.max_upload_size`, then `receive_upload` with that limit.

    Raises:
        InvalidDigestHttpError: ``400`` for a malformed ``Content-Digest``.
        BadRequestHttpError, InputTooLargeHttpError, StorageUnavailableHttpError: as
            `receive_upload`.
    """
    expected_sha256 = parse_content_digest(content_digest)
    check_declared_size(request, settings.max_upload_size)
    return await receive_upload(
        request,
        storage,
        settings.max_upload_size,
        expected_sha256=expected_sha256,
        fields=fields,
        before_file=before_file,
    )
