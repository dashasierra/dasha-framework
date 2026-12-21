"""Tests for fetching files."""

# pylint: disable=protected-access

import hashlib
import http.server
import http.client
import os
import ssl
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock
import socket

from dasha import net
from dasha.net import NetError

Route = dict[str, object]


class _Handler(http.server.BaseHTTPRequestHandler):
    """Answers from the routes of its server."""

    server: "_Server"
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:  # pylint: disable=W0622
        """Say nothing."""

    def do_GET(self) -> None:  # pylint: disable=invalid-name
        """Answer a request."""
        self.server.requests.append((self.path, dict(self.headers)))
        route = self.server.routes.get(self.path)
        if route is None:
            self.send_error(404)
            return
        body = route.get("body", b"")
        assert isinstance(body, bytes)
        etag = route.get("etag")
        if isinstance(etag, str) and self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(int(str(route.get("status", 200))))
        if isinstance(etag, str):
            self.send_header("ETag", etag)
        location = route.get("location")
        if isinstance(location, str):
            self.send_header("Location", location)
        if route.get("unsized"):
            self.send_header("Connection", "close")
            self.close_connection = True
        else:
            self.send_header("Content-Length", str(route.get("claimed", len(body))))
        self.end_headers()
        self.wfile.write(body)


class _Server(http.server.ThreadingHTTPServer):
    """A server of fixed routes."""

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.routes: dict[str, Route] = {}
        self.requests: list[tuple[str, dict[str, str]]] = []


class ServerTests(unittest.TestCase):
    """Tests that need a server and a folder."""

    def setUp(self) -> None:
        self.server = _Server()
        thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        )
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def url(self, path: str = "/file") -> str:
        """An address on the server.

        :param path: The path.
        """
        return f"http://127.0.0.1:{self.server.server_address[1]}{path}"

    def serve(self, path: str = "/file", **route: object) -> None:
        """Add a route.

        :param path: The path.
        :param route: Its status, body and so on.
        """
        self.server.routes[path] = route


class AddressTests(unittest.TestCase):
    """Which addresses may be fetched."""

    def test_https_is_fine(self) -> None:
        """An https address passes."""
        self.assertIsNone(net.url_problem("https://example.com/a/b?c=d"))

    def test_plain_http_is_refused(self) -> None:
        """Plain http does not."""
        self.assertIn("https", net.url_problem("http://example.com/") or "")
        self.assertIn("https", net.url_problem("http://127.0.0.1/") or "")

    def test_plain_http_to_this_computer_when_allowed(self) -> None:
        """Plain http to this computer passes if allowed."""
        for host in ("127.0.0.1", "localhost", "[::1]", "app.localhost"):
            self.assertIsNone(
                net.url_problem(f"http://{host}:8000/x", allow_loopback=True), host
            )
        self.assertIsNotNone(
            net.url_problem("http://example.com/", allow_loopback=True)
        )
        self.assertIsNotNone(
            net.url_problem("http://127.0.0.1.example.com/", allow_loopback=True)
        )

    def test_other_schemes_are_refused(self) -> None:
        """Files, ftp and data addresses do not."""
        for url in ("file:///etc/passwd", "ftp://example.com/x", "data:text/plain,x"):
            self.assertIsNotNone(net.url_problem(url, allow_loopback=True), url)

    def test_odd_addresses_are_refused(self) -> None:
        """So do addresses with a password, no host, spaces or odd characters."""
        for url in (
            "https://user:pass@example.com/",
            "https://user@example.com/",
            "https:///path",
            "https://example.com/a b",
            "https://example.com/\n",
            "https://exämple.com/",
            "https://example.com:99999/",
            "",
        ):
            self.assertIsNotNone(net.url_problem(url), repr(url))


class OpenerTests(unittest.TestCase):
    """What the opener can speak."""

    def schemes(self, url: str) -> set[str]:
        """The schemes an opener can open.

        :param url: The address it is for.
        """
        opener = net._opener(url)  # pylint: disable=protected-access
        return set(opener.handle_open)  # type: ignore[attr-defined]

    def test_https_addresses(self) -> None:
        """An https address gets TLS, and no way to files, ftp or data."""
        names = self.schemes("https://example.com/")
        self.assertIn("https", names)
        for other in ("file", "ftp", "data"):
            self.assertNotIn(other, names)

    def test_local_addresses(self) -> None:
        """A local http address gets plain http, and no TLS."""
        names = self.schemes("http://127.0.0.1:8000/")
        self.assertIn("http", names)
        self.assertNotIn("https", names)

    def test_a_certificate_problem_is_explained(self) -> None:
        """A bad certificate is said to be one."""
        error = ssl.SSLCertVerificationError(1, "bad")
        error.verify_message = "self-signed certificate"
        wrapped = urllib.error.URLError(error)
        self.assertIn(
            "self-signed certificate",
            net._describe(wrapped),  # pylint: disable=protected-access
        )
        self.assertIn(
            "certificate",
            net._describe(wrapped),  # pylint: disable=protected-access
        )


class FetchTests(ServerTests):
    """Getting files."""

    def test_a_file(self) -> None:
        """The body and validator arrive, and the request says what it is."""
        self.serve(body=b"hello", etag='"v1"')
        got = net.fetch(self.url())
        self.assertEqual(
            (got.body, got.etag, got.not_modified), (b"hello", '"v1"', False)
        )
        _, headers = self.server.requests[0]
        self.assertEqual(headers["User-Agent"], net.USER_AGENT)
        self.assertNotIn("If-None-Match", headers)

    def test_unchanged(self) -> None:
        """A matching validator gets "not modified"."""
        self.serve(body=b"hello", etag='"v1"')
        got = net.fetch(self.url(), etag='"v1"')
        self.assertTrue(got.not_modified)
        self.assertEqual(got.body, b"")
        self.assertEqual(self.server.requests[0][1]["If-None-Match"], '"v1"')

    def test_changed(self) -> None:
        """A different validator gets the file."""
        self.serve(body=b"new", etag='"v2"')
        got = net.fetch(self.url(), etag='"v1"')
        self.assertEqual((got.body, got.not_modified), (b"new", False))

    def test_an_unusable_validator_is_dropped(self) -> None:
        """A validator that is not plain text is not passed on."""
        self.serve(body=b"x", etag='"' + "a" * 300 + '"')
        self.assertIsNone(net.fetch(self.url()).etag)

    def test_errors_say_what_happened(self) -> None:
        """A missing file and a server error are errors."""
        with self.assertRaisesRegex(NetError, "404"):
            net.fetch(self.url("/nothing"))
        self.serve(status=500, body=b"oops")
        with self.assertRaisesRegex(NetError, "500"):
            net.fetch(self.url())

    def test_no_server(self) -> None:
        """A server that is not there is an error."""
        refused = urllib.error.URLError(ConnectionRefusedError("refused"))
        with mock.patch.object(net, "_opener") as opener:
            opener.return_value.open.side_effect = refused
            with self.assertRaisesRegex(NetError, "refused"):
                net.fetch(self.url())

    def test_too_large_by_its_length(self) -> None:
        """A file that says it is too large is refused before reading."""
        self.serve(body=b"x" * 100)
        with self.assertRaisesRegex(NetError, "larger than 50"):
            net.fetch(self.url(), limit=50)

    def test_too_large_without_a_length(self) -> None:
        """A file that does not say how large it is is cut off."""
        self.serve(body=b"x" * 5000, unsized=True)
        with self.assertRaisesRegex(NetError, "larger than 1,000"):
            net.fetch(self.url(), limit=1000)

    def test_just_the_limit(self) -> None:
        """A file of exactly the limit is accepted."""
        self.serve(body=b"x" * 1000)
        self.assertEqual(len(net.fetch(self.url(), limit=1000).body), 1000)

    def test_a_short_body(self) -> None:
        """A body that ends before its length is an error."""
        self.serve(body=b"abc", claimed=10)
        with self.assertRaises(NetError):
            net.fetch(self.url(), timeout=2)

    def test_too_slow(self) -> None:
        """A transfer past its deadline is stopped."""
        self.serve(body=b"x" * 200_000)
        # net's own name for the module is replaced, so that the clock the
        # server's thread reads is not
        with mock.patch.object(net, "time") as clock:
            clock.monotonic.side_effect = [0.0, 1000.0, 2000.0]
            with self.assertRaisesRegex(NetError, "too long"):
                net.fetch(self.url(), deadline=5)

    def test_plain_http_elsewhere_is_refused(self) -> None:
        """Nothing is sent to a non-local http address."""
        with self.assertRaisesRegex(NetError, "https"):
            net.fetch("http://example.com/index.json")

    def test_proxies_are_not_used_for_this_computer(self) -> None:
        """A proxy in the environment does not catch local requests."""
        self.serve(body=b"direct")
        proxy = {"HTTP_PROXY": "http://127.0.0.1:9", "http_proxy": "http://127.0.0.1:9"}
        with mock.patch.dict(os.environ, proxy):
            self.assertEqual(net.fetch(self.url()).body, b"direct")


class RedirectTests(ServerTests):
    """Following redirects."""

    def test_a_redirect_is_followed(self) -> None:
        """A redirect to a safe address is followed."""
        self.serve("/old", status=302, location=self.url("/new"))
        self.serve("/new", body=b"moved")
        self.assertEqual(net.fetch(self.url("/old")).body, b"moved")

    def test_a_relative_redirect_is_followed(self) -> None:
        """So is a relative one."""
        self.serve("/old", status=301, location="/new")
        self.serve("/new", body=b"moved")
        self.assertEqual(net.fetch(self.url("/old")).body, b"moved")

    def test_redirects_to_other_schemes_are_refused(self) -> None:
        """A redirect to a file or ftp address is refused."""
        for target in ("file:///etc/passwd", "ftp://example.com/x"):
            self.serve("/old", status=302, location=target)
            with self.assertRaises(NetError, msg=target):
                net.fetch(self.url("/old"))

    def test_redirects_to_plain_http_elsewhere_are_refused(self) -> None:
        """A redirect to a non-local http address is refused."""
        self.serve("/old", status=302, location="http://example.com/x")
        with self.assertRaisesRegex(NetError, "https"):
            net.fetch(self.url("/old"))

    def test_redirects_that_never_end_are_stopped(self) -> None:
        """A loop of redirects is an error."""
        self.serve("/old", status=302, location=self.url("/old"))
        with self.assertRaises(NetError):
            net.fetch(self.url("/old"))

    def test_https_cannot_redirect_to_this_computer(self) -> None:
        """A page on an https site cannot send the desktop to a local server."""
        handler = net._SafeRedirects(allow_loopback=False)  # pylint: disable=W0212
        request = urllib.request.Request("https://example.com/")
        with self.assertRaisesRegex(urllib.error.HTTPError, "redirected"):
            handler.redirect_request(
                request,
                mock.Mock(),
                302,
                "Found",
                mock.Mock(),
                "http://127.0.0.1:8000/admin",
            )


class DownloadTests(ServerTests):
    """Saving files."""

    def test_a_file_with_its_hash(self) -> None:
        """A file whose hash matches is saved."""
        body = b"print('hi')\n"
        self.serve(body=body)
        target = self.folder / "sub" / "app.py"
        size = net.download(
            self.url(), target, sha256=hashlib.sha256(body).hexdigest().upper()
        )
        self.assertEqual(size, len(body))
        self.assertEqual(target.read_bytes(), body)
        self.assertEqual([p.name for p in target.parent.iterdir()], ["app.py"])

    def test_a_wrong_hash_saves_nothing(self) -> None:
        """A file with the wrong hash is not saved, and the old one stays."""
        self.serve(body=b"evil")
        target = self.folder / "app.py"
        target.write_bytes(b"good")
        with self.assertRaisesRegex(NetError, "hash"):
            net.download(self.url(), target, sha256="0" * 64)
        self.assertEqual(target.read_bytes(), b"good")
        self.assertEqual([p.name for p in self.folder.iterdir()], ["app.py"])

    def test_no_hash_asked_for(self) -> None:
        """With no hash given, any file is saved."""
        self.serve(body=b"anything")
        target = self.folder / "any.bin"
        net.download(self.url(), target, sha256=None)
        self.assertEqual(target.read_bytes(), b"anything")

    def test_too_large_saves_nothing(self) -> None:
        """A file past the limit leaves nothing behind."""
        self.serve(body=b"x" * 5000, unsized=True)
        with self.assertRaisesRegex(NetError, "larger"):
            net.download(self.url(), self.folder / "big", sha256=None, limit=1000)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_missing_file_saves_nothing(self) -> None:
        """A 404 leaves nothing behind."""
        with self.assertRaisesRegex(NetError, "404"):
            net.download(self.url("/nope"), self.folder / "x", sha256=None)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_cannot_save(self) -> None:
        """A destination that cannot be written is an error."""
        self.serve(body=b"x")
        blocker = self.folder / "blocker"
        blocker.write_bytes(b"a file, not a folder")
        with self.assertRaisesRegex(NetError, "cannot save"):
            net.download(self.url(), blocker / "x", sha256=None)


class CacheTests(ServerTests):
    """Keeping copies."""

    def setUp(self) -> None:
        super().setUp()
        self.cache = self.folder / "cache" / "index.json"

    def test_first_fetch_is_kept(self) -> None:
        """A fetched file is kept with its validator."""
        self.serve(body=b'{"a": 1}', etag='"v1"')
        got = net.fetch_cached(self.url(), self.cache)
        self.assertEqual((got.body, got.etag, got.problem), (b'{"a": 1}', '"v1"', None))
        self.assertEqual(self.cache.read_bytes(), b'{"a": 1}')

    def test_unchanged_uses_the_kept_copy(self) -> None:
        """An unchanged file is not downloaded again."""
        self.serve(body=b"one", etag='"v1"')
        net.fetch_cached(self.url(), self.cache)
        got = net.fetch_cached(self.url(), self.cache)
        self.assertEqual((got.body, got.problem), (b"one", None))
        self.assertEqual(self.server.requests[1][1]["If-None-Match"], '"v1"')

    def test_changed_replaces_the_kept_copy(self) -> None:
        """A changed file replaces the copy."""
        self.serve(body=b"one", etag='"v1"')
        net.fetch_cached(self.url(), self.cache)
        self.serve(body=b"two", etag='"v2"')
        self.assertEqual(net.fetch_cached(self.url(), self.cache).body, b"two")
        self.assertEqual(self.cache.read_bytes(), b"two")
        self.assertEqual(net.fetch_cached(self.url(), self.cache).body, b"two")

    def test_young_copy_needs_no_request(self) -> None:
        """A copy younger than max_age is used without asking."""
        self.serve(body=b"one")
        net.fetch_cached(self.url(), self.cache, max_age=3600)
        got = net.fetch_cached(self.url(), self.cache, max_age=3600)
        self.assertEqual((got.body, got.problem), (b"one", None))
        self.assertEqual(len(self.server.requests), 1)

    def test_old_copy_is_asked_about(self) -> None:
        """A copy older than max_age is checked with the server."""
        self.serve(body=b"one", etag='"v1"')
        net.fetch_cached(self.url(), self.cache, max_age=3600)
        os.utime(self.cache, (1, 1))
        net.fetch_cached(self.url(), self.cache, max_age=3600)
        self.assertEqual(len(self.server.requests), 2)
        # and being told it is current makes it young again
        net.fetch_cached(self.url(), self.cache, max_age=3600)
        self.assertEqual(len(self.server.requests), 2)

    def test_offline_uses_the_kept_copy(self) -> None:
        """When the server cannot be reached, the copy is used, and says why."""
        self.serve(body=b"one", etag='"v1"')
        net.fetch_cached(self.url(), self.cache)
        self.server.routes.clear()
        got = net.fetch_cached(self.url(), self.cache)
        self.assertEqual(got.body, b"one")
        self.assertIn("404", got.problem or "")

    def test_offline_with_nothing_kept(self) -> None:
        """With no copy, a failure is an error."""
        with self.assertRaises(NetError):
            net.fetch_cached(self.url("/nope"), self.cache)

    def test_unusable_content_is_not_kept(self) -> None:
        """Content that fails the check is not kept, and the old copy is used."""

        def check(body: bytes) -> None:
            if body.startswith(b"bad"):
                raise ValueError("it is bad")

        self.serve(body=b"good", etag='"v1"')
        net.fetch_cached(self.url(), self.cache, check=check)
        self.serve(body=b"bad!", etag='"v2"')
        got = net.fetch_cached(self.url(), self.cache, check=check)
        self.assertEqual(got.body, b"good")
        self.assertIn("it is bad", got.problem or "")
        self.assertEqual(self.cache.read_bytes(), b"good")

    def test_unusable_first_content_is_an_error(self) -> None:
        """With nothing kept, unusable content is an error."""

        def check(body: bytes) -> None:
            raise ValueError("it is bad")

        self.serve(body=b"bad")
        with self.assertRaisesRegex(NetError, "it is bad"):
            net.fetch_cached(self.url(), self.cache, check=check)
        self.assertFalse(self.cache.exists())

    def test_a_kept_copy_that_fails_the_check_is_ignored(self) -> None:
        """A kept copy that is no longer usable is fetched afresh."""
        self.cache.parent.mkdir(parents=True)
        self.cache.write_bytes(b"bad")
        self.cache.with_name("index.json.etag").write_text('"v1"', encoding="ascii")
        self.serve(body=b"good", etag='"v1"')

        def check(body: bytes) -> None:
            if body == b"bad":
                raise ValueError("it is bad")

        got = net.fetch_cached(self.url(), self.cache, check=check, max_age=3600)
        self.assertEqual(got.body, b"good")
        self.assertNotIn("If-None-Match", self.server.requests[0][1])

    def test_a_cache_that_cannot_be_written(self) -> None:
        """Failing to keep a copy does not fail the fetch."""
        self.serve(body=b"one")
        blocker = self.folder / "blocker"
        blocker.write_bytes(b"a file")
        got = net.fetch_cached(self.url(), blocker / "index.json")
        self.assertEqual(got.body, b"one")

    def test_binary_content_is_returned_but_not_kept(self) -> None:
        """Content that is not text is returned, and not kept."""
        self.serve(body=b"\xff\xfe\x00")
        got = net.fetch_cached(self.url(), self.cache)
        self.assertEqual(got.body, b"\xff\xfe\x00")
        self.assertFalse(self.cache.exists())

    def test_an_oversized_kept_copy_is_ignored(self) -> None:
        """A kept copy larger than the limit is not trusted."""
        self.cache.parent.mkdir(parents=True)
        self.cache.write_bytes(b"x" * 100)
        self.serve(body=b"small")
        got = net.fetch_cached(self.url(), self.cache, limit=50, max_age=3600)
        self.assertEqual(got.body, b"small")


class DescribeTests(unittest.TestCase):
    """Saying what went wrong with a transfer."""

    def test_no_answer(self) -> None:
        """Too slow."""
        self.assertIn("in time", net._describe(TimeoutError()))
        self.assertIn("in time", net._describe(socket.timeout()))

    def test_a_reply_that_makes_no_sense(self) -> None:
        """Not understood."""
        problem = net._describe(http.client.BadStatusLine("what"))
        self.assertIn("not understood", problem)


class StreamTests(unittest.TestCase):
    """A body that fails as it arrives."""

    def test_the_connection_dropping(self) -> None:
        """Says so."""
        response = mock.Mock()
        response.headers = {}
        response.read.side_effect = ConnectionResetError("reset")
        with self.assertRaises(net.NetError):
            list(net._stream(response, 100, 10))


class DownloadErrorTests(unittest.TestCase):
    """A download the server refuses."""

    def test_an_http_error_is_explained(self) -> None:
        """Even the one that is not turned into a net error earlier."""
        error = urllib.error.HTTPError("http://127.0.0.1/", 304, "x", {}, None)  # type: ignore[arg-type]
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(net, "_open", side_effect=error):
                with self.assertRaises(net.NetError):
                    net.download("http://127.0.0.1/", Path(folder, "file"), sha256=None)


class CachedFetchTests(unittest.TestCase):
    """Keeping a copy when the file cannot be checked."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.cache = Path(folder.name, "index.json")

    def test_told_nothing_changed_with_nothing_kept(self) -> None:
        """Cannot be right."""
        with mock.patch.object(
            net, "fetch", return_value=net.Fetched(b"", not_modified=True)
        ):
            with self.assertRaises(net.NetError):
                net.fetch_cached("https://example.com/", self.cache)

    def test_a_kept_copy_whose_age_is_unknown(self) -> None:
        """Asked about all the same."""
        self.cache.write_bytes(b"old")
        with (
            mock.patch.object(Path, "stat", side_effect=OSError),
            mock.patch.object(net, "_read_cache", return_value=(b"old", None)),
            mock.patch.object(net, "fetch", return_value=net.Fetched(b"new")),
        ):
            got = net.fetch_cached("https://example.com/", self.cache, max_age=60)
        self.assertEqual(got.body, b"new")

    def test_a_copy_that_cannot_be_freshened(self) -> None:
        """Used all the same."""
        self.cache.write_bytes(b"old")
        with (
            mock.patch.object(os, "utime", side_effect=OSError),
            mock.patch.object(
                net, "fetch", return_value=net.Fetched(b"", not_modified=True)
            ),
        ):
            got = net.fetch_cached("https://example.com/", self.cache)
        self.assertEqual(got.body, b"old")


class DownloadGapTests(unittest.TestCase):
    """Downloads that cannot be saved."""

    def test_a_folder_that_has_no_room_for_the_part_file(self) -> None:
        """Said, with the temporary name never made."""
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch(
                "tempfile.mkstemp", side_effect=OSError(28, "No space left")
            ):
                with self.assertRaisesRegex(net.NetError, "cannot save"):
                    net.download(
                        "https://example.com/x", Path(folder, "out"), sha256=None
                    )
            self.assertEqual(os.listdir(folder), [])

    def test_a_folder_that_cannot_be_made(self) -> None:
        """Said, with nothing to tidy up."""
        with tempfile.TemporaryDirectory() as folder:
            blocker = Path(folder, "file")
            blocker.write_text("x", encoding="utf-8")
            with self.assertRaisesRegex(net.NetError, "cannot save"):
                net.download("https://example.com/x", blocker / "out", sha256=None)


if __name__ == "__main__":
    unittest.main()
