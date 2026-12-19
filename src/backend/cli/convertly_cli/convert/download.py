"""Links as input: `convertly https://site/photo.jpg -t webp` downloads the file first.

Standard library only. The opener knows `http` and `https` and nothing else, so no redirect can
make it read a local file. Messages name the file and the server, never the whole link: its query
may hold a secret.
"""

import contextlib
import http.client
import socket
import ssl
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime
from http import HTTPStatus
from os import utime
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from convertly_core import __version__
from convertly_core.errors import InputTooLargeError, InvalidInputError
from convertly_core.framework.progress import Progress
from convertly_core.infra.names import sanitize_filename
from convertly_core.sizes import human_size

if TYPE_CHECKING:
    from typing import IO

    from convertly_core.framework.progress import ProgressCallback

TIMEOUT_SECONDS: Final = 30.0
_CHUNK: Final = 64 * 1024
_MAX_STEM: Final = 80  # room for the extension and the engine's staging name, in any encoding
_HTML_STARTS: Final = (b"<!doctype html", b"<html")
_HTML_SUFFIXES: Final = frozenset({".html", ".htm", ".xhtml"})
_PATH_SAFE: Final = "/%:@!$&'()*+,;=~"


def is_url(arg: str) -> bool:
    """Whether `arg` is a link to download rather than a path."""
    return arg.lower().startswith(("http://", "https://"))


def url_name(url: str) -> str:
    """A safe file name for `url`: the last part of its path, or `download`."""
    try:
        path = urlsplit(url).path
    except ValueError:
        path = ""
    return _safe_name(unquote(PurePosixPath(path).name))


def fetch(url: str, folder: Path, *, limit: int, progress: ProgressCallback) -> Path:
    """Download `url` into `folder` and return the file, named as the server or the link names it.

    The file takes the server's `Last-Modified` time, if it gives one.

    Raises:
        InvalidInputError: the link is wrong, the server cannot be reached or refuses, the
            download breaks off, or the answer is a web page instead of a file.
        InputTooLargeError: the file is over `limit` bytes; it is never downloaded whole.
    """
    request = urllib.request.Request(  # noqa: S310 - `_ascii` refuses anything but http(s)
        _ascii(url), headers={"User-Agent": f"convertly/{__version__}"}
    )
    try:
        with _opener().open(request, timeout=TIMEOUT_SECONDS) as response:
            name = _response_name(response.headers, response.geturl(), url)
            path = folder / name
            with path.open("wb") as out:
                _copy(response, out, name=name, limit=limit, progress=progress)
            modified = response.headers.get("Last-Modified")
    except (OSError, http.client.HTTPException, ValueError) as exc:
        failure = InvalidInputError(f"cannot download {url_name(url)}: {_reason(exc, url)}")
    else:
        _refuse_web_page(path)
        _set_time(path, modified)
        return path
    raise failure


def _opener() -> urllib.request.OpenerDirector:
    opener = urllib.request.OpenerDirector()
    for handler in (
        urllib.request.ProxyHandler(),
        urllib.request.UnknownHandler(),
        urllib.request.HTTPHandler(),
        urllib.request.HTTPSHandler(),
        urllib.request.HTTPDefaultErrorHandler(),
        urllib.request.HTTPRedirectHandler(),
        urllib.request.HTTPErrorProcessor(),
    ):
        opener.add_handler(handler)
    return opener


def _ascii(url: str) -> str:
    """`url` as it goes over the wire: spaces and other letters encoded, as a browser does it."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").encode("idna").decode("ascii")
        port = parts.port
    except ValueError:  # UnicodeError included
        parts, host, port = None, "", None
    if parts is None or not host or parts.scheme not in ("http", "https"):
        raise InvalidInputError("this link is not valid")
    if parts.username is not None:
        raise InvalidInputError("a link with a user name or password in it is not supported")
    if ":" in host:
        host = f"[{host}]"
    netloc = host if port is None else f"{host}:{port}"
    path = quote(parts.path, safe=_PATH_SAFE) or "/"
    return urlunsplit((parts.scheme, netloc, path, quote(parts.query, safe=f"{_PATH_SAFE}?"), ""))


def _copy(
    response: http.client.HTTPResponse,
    out: IO[bytes],
    *,
    name: str,
    limit: int,
    progress: ProgressCallback,
) -> None:
    declared = response.headers.get("Content-Length", "")
    total = int(declared) if declared.isascii() and declared.isdigit() else None
    if total is not None and total > limit:
        raise InputTooLargeError(f"{name} is {human_size(total)}; the limit is {human_size(limit)}")
    progress(Progress(0.0, "download"))
    size = 0
    while chunk := response.read(_CHUNK):
        size += len(chunk)
        if size > limit:
            raise InputTooLargeError(f"{name} is larger than the limit of {human_size(limit)}")
        out.write(chunk)
        progress(Progress(min(size / total, 1.0) if total is not None else 0.0, "download"))
    if total is not None and size < total:
        raise http.client.IncompleteRead(b"", total - size)


def _response_name(headers: http.client.HTTPMessage, final: str, url: str) -> str:
    """The name in `Content-Disposition`, else of the address redirected to, else of the link."""
    raw = headers.get_filename()
    if raw is not None:
        with contextlib.suppress(UnicodeError):  # header bytes arrive as Latin-1, often UTF-8
            raw = raw.encode("latin-1").decode("utf-8")
        return _safe_name(raw)
    name = url_name(final)
    return name if Path(name).suffix else url_name(url)


def _safe_name(raw: str) -> str:
    """`raw` without folders or characters a system refuses, short enough for every file system."""
    if not raw.strip(" ./\\"):
        return "download"
    name = Path(sanitize_filename(raw).rstrip(". ") or "download")
    suffix = name.suffix if len(name.suffix) <= 16 else ""  # noqa: PLR2004 - a plausible extension
    return f"{name.name.removesuffix(suffix)[:_MAX_STEM]}{suffix}"


def _reason(exc: Exception, url: str) -> str:
    """Why a download failed, for people."""
    host = urlsplit(url).hostname
    if isinstance(exc, urllib.error.HTTPError):
        return f"{host} answered {exc.code} {_phrase(exc.code)}".rstrip()
    inner = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    match inner:
        case TimeoutError():
            reason = f"{host} took too long to answer"
        case socket.gaierror():
            reason = f"{host} was not found"
        case ssl.SSLCertVerificationError():
            reason = f"the certificate of {host} is not valid"
        case http.client.IncompleteRead():
            reason = "the connection broke off before the whole file arrived"
        case OSError(strerror=str() as said):
            reason = said
        case _:
            reason = str(inner) or type(inner).__name__
    return reason


def _phrase(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return ""


def _refuse_web_page(path: Path) -> None:
    """A link to a page about a picture is an easy mistake; "unknown format" would not explain it."""
    if path.suffix.lower() in _HTML_SUFFIXES:
        return
    with path.open("rb") as f:
        head = f.read(512)
    if head.removeprefix(b"\xef\xbb\xbf").lstrip().lower().startswith(_HTML_STARTS):
        raise InvalidInputError("the link opens a web page, not a file; copy the file's own link")


def _set_time(path: Path, modified: str | None) -> None:
    try:
        when = parsedate_to_datetime(modified or "").timestamp()
        utime(path, (when, when))
    except ValueError, OverflowError, OSError:
        return
