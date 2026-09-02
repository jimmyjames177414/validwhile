"""Conditional revalidation over HTTP -- RFC 9110 section 13.1.1, used as intended.

This is the one place validwhile touches the network, and it is the clearest illustration of
why UNKNOWN exists. A timeout is not evidence that the pricing page still says what you wrote
down. It is evidence that you do not know.

Honest caveat, repeated in the README: this predicate is only as good as the server. Plenty of
sites send no ``ETag`` at all, or send a new one on every request because the page has a
timestamp in the footer. The first case reports UNKNOWN forever; the second reports FAIL
forever. Neither is a bug here.
"""

from __future__ import annotations

import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime
from typing import Any, ClassVar
from urllib.parse import urlsplit

from ..models import Memory, ValidityContract
from .base import EvalContext, Predicate, PredicateResult, failed, passed, register, unknown

USER_AGENT = "validwhile/0.1 (+https://github.com/jimmyjames177414/validwhile)"

#: Enough of the body to let the connection close cleanly; we never need the content.
_DRAIN_BYTES = 4096

_GONE = {404, 410}


class _ConditionalHttp(Predicate):
    """Shared machinery for If-None-Match and If-Modified-Since."""

    network = True
    #: Request header carrying the stored validator.
    request_header: ClassVar[str]
    #: Response header holding the current validator.
    response_header: ClassVar[str]
    #: Contract parameter the validator is stored under.
    param: ClassVar[str]

    def _fetch(
        self, url: str, validator: str | None, ctx: EvalContext
    ) -> tuple[int | None, dict[str, str], str | None]:
        """Return ``(status, headers, error)``. ``error`` set means we could not look."""
        scheme = urlsplit(url).scheme.lower()
        if scheme not in {"http", "https"}:
            # file:// would turn an imported store into a local file reader. Refuse.
            return None, {}, f"refusing scheme {scheme or '(none)'}: only http and https"

        headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
        if validator:
            headers[self.request_header] = validator
        request = urllib.request.Request(url, headers=headers, method="GET")  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=ctx.timeout) as response:  # noqa: S310
                response.read(_DRAIN_BYTES)
                return int(response.status), _headers(response.headers), None
        except urllib.error.HTTPError as exc:
            # urllib raises for 304 as well as for real errors; 304 is the success path.
            found = _headers(exc.headers) if exc.headers is not None else {}
            exc.close()
            return int(exc.code), found, None
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return None, {}, f"{type(exc).__name__}: {exc}"

    def _compare(self, stored: str, current: str) -> bool:
        return stored == current

    def evaluate(self, memory: Memory, ctx: EvalContext) -> PredicateResult:
        contract = memory.valid_while
        url = contract.get("url")
        if not isinstance(url, str) or not url:
            return unknown("contract has no url")
        stored = contract.get(self.param)
        if not isinstance(stored, str) or not stored:
            return unknown(f"contract has no {self.param} to compare against")
        if ctx.offline:
            return unknown(f"{url} not checked: --offline was requested", url=url)

        status, headers, error = self._fetch(url, stored, ctx)
        detail: dict[str, Any] = {"url": url, "status": status, f"stored_{self.param}": stored}
        if error is not None or status is None:
            return unknown(
                f"{url} unreachable ({error or 'no status'}) - could not verify", **detail
            )

        if status == 304:
            return passed(f"{url} unchanged (304 Not Modified)", **detail)
        if status in _GONE:
            return failed(f"{url} no longer exists (HTTP {status})", **detail)
        if not 200 <= status < 300:
            return unknown(f"{url} returned HTTP {status} - could not verify", **detail)

        current = headers.get(self.response_header.lower())
        detail[f"current_{self.param}"] = current
        if current is None:
            return unknown(
                f"{url} sends no {self.response_header} header, so staleness cannot be "
                "determined this way",
                **detail,
            )
        if self._compare(stored, current):
            return passed(f"{url} unchanged ({self.response_header} matches)", **detail)
        return failed(f"{url} changed ({self.response_header} differs)", **detail)

    def anchor(self, memory: Memory, ctx: EvalContext) -> ValidityContract | None:
        url = memory.valid_while.get("url")
        if not isinstance(url, str) or not url or ctx.offline:
            return None
        status, headers, error = self._fetch(url, None, ctx)
        if error is not None or status is None or not 200 <= status < 300:
            return None
        current = headers.get(self.response_header.lower())
        if current is None:
            return None
        return memory.valid_while.with_params(url=url, **{self.param: current})


class UrlEtag(_ConditionalHttp):
    """Valid while the URL's ``ETag`` is unchanged."""

    type = "url_etag"
    summary = "A URL's ETag is unchanged (conditional GET, RFC 9110 13.1.1)"
    required = ("url", "etag")
    request_header = "If-None-Match"
    response_header = "ETag"
    param = "etag"


class UrlLastModified(_ConditionalHttp):
    """Valid while the URL's ``Last-Modified`` is not newer than the recorded one."""

    type = "url_last_modified"
    summary = "A URL's Last-Modified is no newer than the recorded value"
    required = ("url", "last_modified")
    request_header = "If-Modified-Since"
    response_header = "Last-Modified"
    param = "last_modified"

    def _compare(self, stored: str, current: str) -> bool:
        # Compare as dates when both parse; HTTP-date has three legal formats and byte
        # equality would report a false change on a server that switched between them.
        try:
            return parsedate_to_datetime(current) <= parsedate_to_datetime(stored)
        except (TypeError, ValueError):
            return stored == current


def _headers(raw: Any) -> dict[str, str]:
    """Lower-case header names; HTTP field names are case-insensitive."""
    return {str(key).lower(): str(value) for key, value in raw.items()}


register(UrlEtag())
register(UrlLastModified())
