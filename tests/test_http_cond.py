"""Conditional HTTP against a real local server.

A loopback ``http.server`` on an ephemeral port, not a mock and not the internet: the request
really is built, sent, and parsed, and the suite still runs with the network cable out. These
are not marked ``live`` because they need no external service.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from helpers import FIXED_NOW
from validwhile.models import Memory
from validwhile.predicates import EvalContext, get
from validwhile.states import Verdict

ETAG = '"v1-abcdef"'
NEW_ETAG = '"v2-999999"'
LAST_MODIFIED = "Wed, 21 Oct 2026 07:28:00 GMT"
NEWER_MODIFIED = "Fri, 23 Oct 2026 09:00:00 GMT"

MemoryFactory = Callable[..., Memory]

ETAG_PREDICATE = get("url_etag")
MODIFIED_PREDICATE = get("url_last_modified")


class Handler(BaseHTTPRequestHandler):
    """Serves a handful of routes, each standing for one real-world server behaviour."""

    protocol_version = "HTTP/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send(self, status: int, headers: dict[str, str], body: bytes = b"") -> None:
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path
        if path == "/etag":
            if self.headers.get("If-None-Match") == ETAG:
                self._send(304, {"ETag": ETAG})
            else:
                self._send(200, {"ETag": ETAG}, b"pricing: 3 tiers\n")
        elif path == "/etag-rotated":
            # A server that ignores conditional requests but does send a (new) validator.
            self._send(200, {"ETag": NEW_ETAG}, b"pricing: 4 tiers\n")
        elif path == "/no-etag":
            self._send(200, {}, b"no validator at all\n")
        elif path == "/gone":
            self._send(404, {}, b"not found\n")
        elif path == "/boom":
            self._send(500, {}, b"server error\n")
        elif path == "/lastmod":
            since = self.headers.get("If-Modified-Since")
            if since == LAST_MODIFIED:
                self._send(304, {"Last-Modified": LAST_MODIFIED})
            else:
                self._send(200, {"Last-Modified": LAST_MODIFIED}, b"body\n")
        elif path == "/lastmod-newer":
            self._send(200, {"Last-Modified": NEWER_MODIFIED}, b"updated body\n")
        elif path == "/lastmod-same-other-format":
            # Same instant, different legal HTTP-date spelling (RFC 850).
            self._send(200, {"Last-Modified": "Wednesday, 21-Oct-26 07:28:00 GMT"}, b"body\n")
        else:  # pragma: no cover -- only reached if a test typos a route
            self._send(404, {}, b"unknown route\n")


@pytest.fixture(scope="module")
def base_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def http_ctx(tmp_path: Path) -> EvalContext:
    return EvalContext(repo_root=tmp_path, now=FIXED_NOW, timeout=10.0)


# -- ETag ------------------------------------------------------------------------------


def test_304_passes(base_url: str, http_ctx: EvalContext, make_memory: MemoryFactory) -> None:
    memory = make_memory("url_etag", url=f"{base_url}/etag", etag=ETAG)
    result = ETAG_PREDICATE.evaluate(memory, http_ctx)
    assert result.verdict is Verdict.PASS
    assert result.detail["status"] == 304


def test_changed_etag_fails(
    base_url: str, http_ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("url_etag", url=f"{base_url}/etag-rotated", etag=ETAG)
    result = ETAG_PREDICATE.evaluate(memory, http_ctx)
    assert result.verdict is Verdict.FAIL
    assert result.detail["current_etag"] == NEW_ETAG


def test_200_with_the_same_etag_passes(
    base_url: str, http_ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """Some servers ignore If-None-Match. A matching validator is still a pass."""
    memory = make_memory("url_etag", url=f"{base_url}/etag-rotated", etag=NEW_ETAG)
    assert ETAG_PREDICATE.evaluate(memory, http_ctx).verdict is Verdict.PASS


def test_server_without_an_etag_is_unknown_not_valid(
    base_url: str, http_ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """The honest answer when the server offers no validator: we cannot tell."""
    memory = make_memory("url_etag", url=f"{base_url}/no-etag", etag=ETAG)
    result = ETAG_PREDICATE.evaluate(memory, http_ctx)
    assert result.verdict is Verdict.UNKNOWN
    assert "sends no ETag header" in result.reason


def test_404_is_a_definite_change(
    base_url: str, http_ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("url_etag", url=f"{base_url}/gone", etag=ETAG)
    result = ETAG_PREDICATE.evaluate(memory, http_ctx)
    assert result.verdict is Verdict.FAIL
    assert "no longer exists" in result.reason


def test_500_is_unknown(base_url: str, http_ctx: EvalContext, make_memory: MemoryFactory) -> None:
    """A broken server says nothing about the claim, so neither do we."""
    memory = make_memory("url_etag", url=f"{base_url}/boom", etag=ETAG)
    result = ETAG_PREDICATE.evaluate(memory, http_ctx)
    assert result.verdict is Verdict.UNKNOWN
    assert result.detail["status"] == 500


def test_anchor_records_the_current_etag(
    base_url: str, http_ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("url_etag", url=f"{base_url}/etag")
    contract = ETAG_PREDICATE.anchor(memory, http_ctx)
    assert contract is not None
    assert contract.get("etag") == ETAG


def test_anchor_returns_none_when_the_server_has_no_validator(
    base_url: str, http_ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("url_etag", url=f"{base_url}/no-etag")
    assert ETAG_PREDICATE.anchor(memory, http_ctx) is None


def test_anchor_is_skipped_when_offline(
    base_url: str, http_ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory("url_etag", url=f"{base_url}/etag")
    assert ETAG_PREDICATE.anchor(memory, replace(http_ctx, offline=True)) is None


# -- Last-Modified ----------------------------------------------------------------------


def test_last_modified_304_passes(
    base_url: str, http_ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory(
        "url_last_modified", url=f"{base_url}/lastmod", last_modified=LAST_MODIFIED
    )
    assert MODIFIED_PREDICATE.evaluate(memory, http_ctx).verdict is Verdict.PASS


def test_newer_last_modified_fails(
    base_url: str, http_ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    memory = make_memory(
        "url_last_modified", url=f"{base_url}/lastmod-newer", last_modified=LAST_MODIFIED
    )
    assert MODIFIED_PREDICATE.evaluate(memory, http_ctx).verdict is Verdict.FAIL


def test_the_same_instant_in_another_http_date_format_still_passes(
    base_url: str, http_ctx: EvalContext, make_memory: MemoryFactory
) -> None:
    """HTTP-date has three legal spellings; byte equality would cry wolf on a format change."""
    memory = make_memory(
        "url_last_modified",
        url=f"{base_url}/lastmod-same-other-format",
        last_modified=LAST_MODIFIED,
    )
    assert MODIFIED_PREDICATE.evaluate(memory, http_ctx).verdict is Verdict.PASS
