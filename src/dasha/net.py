"""Fetching files over HTTPS, with the standard library alone."""

import functools
import hashlib
import http.client
import ipaddress
import os
import socket
import ssl
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, cast

import dasha
from dasha.config import write_atomically

USER_AGENT = f"dasha-framework/{dasha.__version__}"
"""What requests say they are from."""
TIMEOUT = 15.0
"""Seconds to wait for the server at each step."""
DEADLINE = 120.0
"""Seconds a whole transfer may take."""
MAX_SIZE = 4 * 1024 * 1024
"""Default most bytes to accept."""
_CHUNK = 64 * 1024
_MAX_ETAG = 200


class NetError(Exception):
    """A transfer failed; the message says why."""


@dataclass(frozen=True)
class Fetched:
    """What a request brought back."""

    body: bytes
    """The content, or empty if ``not_modified``."""
    etag: str | None = None
    """The server's validator for it, if it gave one."""
    not_modified: bool = False
    """Whether the server said the copy given by ``etag`` is current."""


@dataclass(frozen=True)
class Cached:
    """A fetched or kept copy."""

    body: bytes
    """The content."""
    etag: str | None = None
    """The server's validator for it."""
    problem: str | None = None
    """Why a kept copy is shown though a newer one was wanted, if it is."""


# Addresses


def _is_loopback(host: str) -> bool:
    """Whether a host is this computer.

    :param host: The host name or address.
    """
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def url_problem(url: str, *, allow_loopback: bool = False) -> str | None:
    """Why an address may not be fetched, or ``None``.

    :param url: The address.
    :param allow_loopback: Whether plain ``http`` to this computer is allowed.
    """
    if not url.isascii() or any(ord(char) <= 32 or ord(char) == 127 for char in url):
        return "has spaces, control characters or non-ASCII characters"
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
        _ = parts.port
    except ValueError:
        return "is not a valid address"
    if parts.scheme == "https":
        pass
    elif parts.scheme == "http" and allow_loopback and host and _is_loopback(host):
        pass
    else:
        return "must start with https://"
    if not host:
        return "has no host"
    if parts.username is not None or parts.password is not None:
        return "must not hold a name or password"
    return None


def _is_plain_loopback(url: str) -> bool:
    """Whether an address is ``http`` to this computer.

    :param url: The address.
    """
    return url.startswith("http:") and url_problem(url, allow_loopback=True) is None


# Requests


class _SafeRedirects(urllib.request.HTTPRedirectHandler):
    """Follows redirects only to addresses that may be fetched."""

    def __init__(self, allow_loopback: bool) -> None:
        super().__init__()
        self.allow_loopback = allow_loopback

    def redirect_request(  # pylint: disable=too-many-positional-arguments
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        """Refuse an unsafe address.

        :param req: The request.
        :param fp: The reply.
        :param code: The status code.
        :param msg: The status message.
        :param headers: The reply's headers.
        :param newurl: Where it redirects to.
        """
        problem = url_problem(newurl, allow_loopback=self.allow_loopback)
        if problem is not None:
            raise urllib.error.HTTPError(
                req.full_url,
                code,
                f"redirected to an address that {problem}",
                headers,
                fp,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@functools.cache
def _tls_context() -> ssl.SSLContext:
    """The TLS settings, made once: loading the certificates is slow."""
    return ssl.create_default_context()


def _opener(url: str) -> urllib.request.OpenerDirector:
    """An opener that speaks HTTPS, and ``http`` only to this computer.

    :param url: The address it is for.
    """
    local = _is_plain_loopback(url)
    opener = urllib.request.OpenerDirector()
    # Built by hand, not with build_opener, so that it cannot open file:,
    # ftp: or data: addresses, which a redirect could otherwise name.
    handlers: list[urllib.request.BaseHandler] = [
        urllib.request.ProxyHandler({} if local else None),
        _SafeRedirects(allow_loopback=local),
        urllib.request.HTTPDefaultErrorHandler(),
        urllib.request.HTTPErrorProcessor(),
    ]
    if local:
        handlers.append(urllib.request.HTTPHandler())
    else:
        handlers.append(urllib.request.HTTPSHandler(context=_tls_context()))
    for handler in handlers:
        opener.add_handler(handler)
    return opener


def _describe(error: BaseException) -> str:
    """What went wrong, for a person.

    :param error: The failure.
    """
    if isinstance(error, urllib.error.HTTPError):
        return f"the server answered {error.code} {error.reason}"
    if isinstance(error, urllib.error.URLError):
        return (
            _describe(error.reason)
            if isinstance(error.reason, BaseException)
            else str(error.reason)
        )
    if isinstance(error, ssl.SSLCertVerificationError):
        return f"its certificate could not be verified ({error.verify_message})"
    if isinstance(error, (TimeoutError, socket.timeout)):
        return "the server did not answer in time"
    if isinstance(error, http.client.HTTPException):
        return f"the server's reply was not understood ({error})"
    return str(error) or type(error).__name__


def _open(
    url: str, headers: Mapping[str, str], timeout: float
) -> http.client.HTTPResponse:
    """Start a request.

    :param url: The address.
    :param headers: Extra request headers.
    :param timeout: Seconds to wait at each step.
    """
    problem = url_problem(url, allow_loopback=True)
    if problem is not None:
        raise NetError(f"{url[:80]!r} {problem}")
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, **headers}, method="GET"
    )
    try:
        return cast(
            http.client.HTTPResponse, _opener(url).open(request, timeout=timeout)
        )
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == 304:
            raise
        raise NetError(_describe(error)) from error
    except (OSError, http.client.HTTPException, ValueError) as error:
        raise NetError(_describe(error)) from error


def _stream(
    response: http.client.HTTPResponse, limit: int, deadline: float
) -> Iterator[bytes]:
    """A reply's body, in chunks.

    :param response: The reply.
    :param limit: Most bytes allowed.
    :param deadline: Seconds the whole body may take.
    """
    declared = response.headers.get("Content-Length", "")
    if declared.isdigit() and int(declared) > limit:
        raise NetError(f"it is larger than {limit:,} bytes")
    end = time.monotonic() + deadline
    total = 0
    try:
        while chunk := response.read(_CHUNK):
            total += len(chunk)
            if total > limit:
                raise NetError(f"it is larger than {limit:,} bytes")
            if time.monotonic() > end:
                raise NetError("it took too long")
            yield chunk
    except (OSError, http.client.HTTPException) as error:
        raise NetError(_describe(error)) from error
    # read(n) does not complain of a body that stops short of its length
    if declared.isdigit() and total != int(declared):
        raise NetError("it ended before all of it arrived")


def _etag(response: http.client.HTTPResponse) -> str | None:
    """The reply's validator, if usable.

    :param response: The reply.
    """
    value = response.headers.get("ETag")
    if value and value.isascii() and value.isprintable() and len(value) <= _MAX_ETAG:
        return value
    return None


def fetch(
    url: str,
    *,
    limit: int = MAX_SIZE,
    etag: str | None = None,
    timeout: float = TIMEOUT,
    deadline: float = DEADLINE,
) -> Fetched:
    """Get a file.

    :param url: An ``https`` address (``http`` only to this computer).
    :param limit: Most bytes to accept.
    :param etag: The validator of a copy held, so an unchanged file is not sent.
    :param timeout: Seconds to wait at each step.
    :param deadline: Seconds the whole transfer may take.
    """
    headers = {"If-None-Match": etag} if etag else {}
    try:
        response = _open(url, headers, timeout)
    except urllib.error.HTTPError:
        return Fetched(body=b"", etag=etag, not_modified=True)
    with response:
        body = b"".join(_stream(response, limit, deadline))
        return Fetched(body=body, etag=_etag(response))


def download(
    url: str,
    destination: Path,
    *,
    sha256: str | None,
    limit: int = MAX_SIZE,
    timeout: float = TIMEOUT,
    deadline: float = DEADLINE,
) -> int:
    """Save a file, whole or not at all; return its size.

    :param url: An ``https`` address (``http`` only to this computer).
    :param destination: Where to put it.
    :param sha256: The digest it must have, as hex, or ``None`` to skip checking.
    :param limit: Most bytes to accept.
    :param timeout: Seconds to wait at each step.
    :param deadline: Seconds the whole transfer may take.
    """
    wanted = sha256.lower() if sha256 is not None else None
    digest = hashlib.sha256()
    size = 0
    temporary = ""
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(
            dir=destination.parent, prefix=f".{destination.name}.", suffix=".part"
        )
        with os.fdopen(handle, "wb") as file, _open(url, {}, timeout) as response:
            for chunk in _stream(response, limit, deadline):
                digest.update(chunk)
                size += len(chunk)
                file.write(chunk)
        if wanted is not None and digest.hexdigest() != wanted:
            raise NetError("what arrived is not the file expected (its hash differs)")
        os.replace(temporary, destination)
    except urllib.error.HTTPError as error:
        raise NetError(_describe(error)) from error
    except OSError as error:
        raise NetError(
            f"cannot save {destination}: {error.strerror or error}"
        ) from error
    finally:
        try:
            os.unlink(temporary)  # an empty name is no file, so nothing happens
        except OSError:
            pass  # moved into place, or never made
    return size


# Kept copies


def _etag_path(cache: Path) -> Path:
    """Where a cached file's validator is kept.

    :param cache: The cached file.
    """
    return cache.with_name(cache.name + ".etag")


def _read_cache(cache: Path, limit: int) -> tuple[bytes, str | None] | None:
    """A kept copy and its validator, if there is a usable one.

    :param cache: The cached file.
    :param limit: Largest size to trust.
    """
    try:
        if cache.stat().st_size > limit:
            return None
        body = cache.read_bytes()
    except OSError:
        return None
    try:
        etag = _etag_path(cache).read_text(encoding="ascii").strip() or None
    except (OSError, UnicodeDecodeError):
        etag = None
    return body, etag


def _write_cache(cache: Path, body: bytes, etag: str | None) -> None:
    """Keep a copy, if it can be kept.

    :param cache: The cached file.
    :param body: The content, which must be UTF-8 text.
    :param etag: Its validator.
    """
    try:
        text = body.decode("utf-8")
        cache.parent.mkdir(parents=True, exist_ok=True)
        # The validator goes first, so a failure part-way leaves a copy that
        # is fetched again rather than one the server calls current.
        _etag_path(cache).unlink(missing_ok=True)
        write_atomically(cache, text, newline="")
        if etag:
            write_atomically(_etag_path(cache), etag + "\n", encoding="ascii")
    except (OSError, UnicodeDecodeError):
        pass  # keeping a copy only saves time


def fetch_cached(
    url: str,
    cache: Path,
    *,
    max_age: float = 0.0,
    check: Callable[[bytes], None] | None = None,
    limit: int = MAX_SIZE,
    timeout: float = TIMEOUT,
    deadline: float = DEADLINE,
) -> Cached:
    """Get a text file, keeping a copy to use if it cannot be had.

    :param url: An ``https`` address (``http`` only to this computer).
    :param cache: Where to keep the copy.
    :param max_age: Seconds a kept copy is used without asking the server.
    :param check: Raises ``ValueError`` for content that must not be kept or used.
    :param limit: Most bytes to accept.
    :param timeout: Seconds to wait at each step.
    :param deadline: Seconds the whole transfer may take.
    """
    kept = _read_cache(cache, limit)
    if kept is not None and check is not None:
        try:
            check(kept[0])
        except ValueError:
            kept = None
    if kept is not None and max_age > 0:
        try:
            if time.time() - cache.stat().st_mtime < max_age:
                return Cached(body=kept[0], etag=kept[1])
        except OSError:
            pass
    try:
        got = fetch(
            url,
            limit=limit,
            etag=kept[1] if kept is not None else None,
            timeout=timeout,
            deadline=deadline,
        )
        if got.not_modified:
            if kept is None:
                raise NetError("the server sent nothing, though nothing was kept")
            try:
                os.utime(cache)  # fresh again, for max_age
            except OSError:
                pass
            return Cached(body=kept[0], etag=kept[1])
        if check is not None:
            try:
                check(got.body)
            except ValueError as error:
                raise NetError(f"what arrived is unusable: {error}") from error
    except NetError as error:
        if kept is None:
            raise
        return Cached(body=kept[0], etag=kept[1], problem=str(error))
    _write_cache(cache, got.body, got.etag)
    return Cached(body=got.body, etag=got.etag)
