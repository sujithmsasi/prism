"""One HTTPS call with the standard library, shared by the connectors that talk to an API over HTTP (D177).

A connector wraps `send` in its own `Transport`, so tests and stand-in services swap the network without touching
sign-in, paging or retry code.
"""

from __future__ import annotations

import http.client
import ssl
import urllib.error
import urllib.parse
import urllib.request


class Unreachable(RuntimeError):
    """The host did not answer: no network, a refused or dropped connection, a timeout, a certificate problem."""


class TooLarge(RuntimeError):
    """The answer is bigger than the caller allows."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib follows a redirect to any host and sends the same headers there, a sign-in header included. The caller
    looks at the 3xx answer instead and decides."""

    def redirect_request(self, *_args, **_kwargs):  # noqa: ANN002, ANN003, ANN201
        return None


def _read(resp, max_bytes: int | None) -> bytes:  # noqa: ANN001
    if max_bytes is None:
        return resp.read()
    raw = resp.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise TooLarge(f"the answer is larger than {max_bytes // (1024 * 1024)} MB")
    return raw


def send(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float, *,
         follow_redirects: bool = True, context: ssl.SSLContext | None = None,
         max_bytes: int | None = None) -> tuple[int, dict[str, str], bytes]:
    """The call: (status, response headers with lower-case names, body). Any status is returned, not raised."""
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        if follow_redirects and context is None:
            resp = urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 (the caller checks the URL)
        else:
            handlers: list[urllib.request.BaseHandler] = [] if follow_redirects else [_NoRedirect()]
            if context is not None:
                handlers.append(urllib.request.HTTPSHandler(context=context))
            resp = urllib.request.build_opener(*handlers).open(req, timeout=timeout)
        with resp:
            return (getattr(resp, "status", 200), {k.lower(): v for k, v in resp.headers.items()},
                    _read(resp, max_bytes))
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, exc.read() or b""
    except http.client.HTTPException as exc:  # dropped in the middle, or not HTTP. Its text can hold the address
        host = urllib.parse.urlparse(url).netloc.rpartition("@")[2]
        raise Unreachable(f"{host} did not send a whole answer ({type(exc).__name__})") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        host = urllib.parse.urlparse(url).netloc.rpartition("@")[2]
        raise Unreachable(f"could not reach {host}: {getattr(exc, 'reason', exc)}") from None
