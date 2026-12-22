"""Read a pasted curl command as text, to fill in a REST API connection and request (D176, D177).

The command is never run. A key, token or password in it goes to the connection, and the cleaned text that is kept or
shown has [secret] in its place. A browser cookie is refused: it belongs to a person and ends soon.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import shlex
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from prism.connectors.rest_api.connection import Connection, ConnectionInvalid
from prism.core.spec import looks_secret

HIDDEN = "[secret]"
MAX_CHARS = 20_000
# curl options that take a value we do not need; every other unknown option is treated as a switch.
WITH_VALUE = {"-o", "--output", "-A", "--user-agent", "-e", "--referer", "-m", "--max-time", "--connect-timeout",
              "--retry", "--retry-delay", "-w", "--write-out", "-x", "--proxy", "--cacert", "--cert", "--key",
              "--resolve", "-c", "--cookie-jar", "-K", "--config", "--tls-max", "--ciphers", "-T", "--upload-file",
              "-F", "--form", "--limit-rate", "-D", "--dump-header", "--http-version", "--interface"}
PLAIN_HEADERS = {"accept", "accept-encoding", "accept-language", "content-type", "content-length", "user-agent",
                 "host", "connection", "cache-control", "pragma", "origin", "referer", "dnt", "priority"}
BROWSER_HEADERS = ("sec-", "x-requested-with")

PAGE_NAMES = {"page", "pagenumber", "pageno", "pageindex", "pagenum"}
OFFSET_NAMES = {"offset", "skip", "start", "startindex", "startat"}
CURSOR_NAMES = {"cursor", "after", "nextcursor", "pagetoken", "nexttoken", "startingafter", "continuationtoken",
                "nextpagetoken", "continuation"}
SIZE_NAMES = {"limit", "pagesize", "perpage", "size", "count", "maxresults", "top", "take", "pagelimit"}
FROM_NAMES = re.compile(r"(from|since|after|start|begin|gte?|min)$")
TO_NAMES = re.compile(r"(to|until|till|before|end|lte?|max)$")
CHANGED = re.compile(r"updat|modif|chang|lastsync")


class CurlError(ValueError):
    """Text PRISM cannot use; the message is safe to show."""


@dataclass
class CurlRead:
    connection: Connection
    request: dict[str, Any]
    paging: dict[str, Any] | None = None
    window: dict[str, Any] | None = None
    clean: str = ""
    notes: list[str] = field(default_factory=list)
    hidden: bool = False  # the command is one PRISM cleaned before: its key is not in the text


def _words(text: str) -> list[str]:
    text = text.strip().removeprefix("$ ").strip()
    if not text:
        raise CurlError("paste the curl command first")
    if len(text) > MAX_CHARS:
        raise CurlError("this text is too long to be one curl command")
    text = re.sub(r"[\\^`]\r?\n", " ", text)  # line breaks of bash, Windows and PowerShell
    text = re.sub(r"\$'((?:[^'\\]|\\.)*)'", lambda m: shlex.quote(m.group(1).replace("\\'", "'")), text)
    try:
        words = shlex.split(text.replace("\n", " "))
    except ValueError as exc:
        raise CurlError("a quote in this command is not closed. Copy the whole command again") from exc
    if not words or words[0].rsplit("/", 1)[-1].lower() not in ("curl", "curl.exe"):
        raise CurlError("this does not look like a curl command. It should start with curl")
    return words[1:]


def _squash(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _value(text: str) -> bool | int | str:
    if text in ("true", "false"):
        return text == "true"
    return int(text) if re.fullmatch(r"0|[1-9]\d{0,14}", text) else text


def _time_format(value: str) -> str | None:
    if re.fullmatch(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d.*", value):
        return "iso_utc"
    if re.fullmatch(r"\d{4}-\d\d-\d\d", value):
        return "date"
    if re.fullmatch(r"\d{13}", value):
        return "epoch_millis"
    if re.fullmatch(r"1\d{9}", value):
        return "epoch_seconds"
    return None


def read(text: str) -> CurlRead:
    words = _words(text)
    url, method, get_flag = "", "", False
    headers: list[tuple[str, str]] = []
    data: list[str] = []
    user = ""
    clean = ["curl"]
    secrets: list[str] = []
    it = iter(words)

    def take(name: str) -> str:
        try:
            return next(it)
        except StopIteration:
            raise CurlError(f"{name} has nothing after it. Copy the whole command again") from None

    for word in it:
        name, eq, attached = word.partition("=") if word.startswith("--") else (word, "", "")
        if not word.startswith("--") and re.match(r"-[XHdubA]\S", word):  # -XPOST
            name, eq, attached = word[:2], "=", word[2:]
        value = (lambda name=name, eq=eq, attached=attached: attached if eq else take(name))
        if name in ("-X", "--request"):
            method = value().upper()
        elif name in ("-H", "--header"):
            key, _, val = value().partition(":")
            headers.append((key.strip(), val.strip()))
        elif name in ("-d", "--data", "--data-raw", "--data-binary", "--data-ascii", "--json", "--data-urlencode"):
            data.append(value())
        elif name in ("-u", "--user"):
            user = value()
        elif name == "--url":
            url = value()
        elif name in ("-G", "--get"):
            get_flag = True
        elif name in ("-b", "--cookie"):
            raise CurlError("this command signs in with a browser cookie. A cookie belongs to a person and ends "
                            "soon. Ask the API's team for an API key or a client id and secret")
        elif name == "--oauth2-bearer":
            headers.append(("Authorization", f"Bearer {value()}"))
        elif name in WITH_VALUE:
            value()
        elif name.startswith("-"):
            continue
        elif not url:
            url = word
        else:
            raise CurlError("this command has more than one address. Paste one call at a time")
    if not url:
        raise CurlError("this command has no address in it")
    if "://" not in url:
        url = f"https://{url}"
    parsed = urllib.parse.urlparse(url)
    notes: list[str] = []
    auth: dict[str, str] = {}

    def sign_in(found: dict[str, str]) -> None:
        if auth and auth.get("flow") != found["flow"]:
            notes.append("The command has more than one sign-in. PRISM kept the first one.")
            return
        if not auth:
            auth.update(found)

    if parsed.username:
        user = user or f"{urllib.parse.unquote(parsed.username)}:{urllib.parse.unquote(parsed.password or '')}"
    if user:
        name, _, password = user.partition(":")
        sign_in({"flow": "basic", "username": name, "password": password})
        secrets += [password]
    kept: dict[str, str] = {}
    for key, val in headers:
        low = key.lower()
        if low == "cookie":
            raise CurlError("this command signs in with a browser cookie. A cookie belongs to a person and ends "
                            "soon. Ask the API's team for an API key or a client id and secret")
        if low == "authorization":
            kind, _, rest = val.partition(" ")
            rest = rest.strip()
            secrets.append(rest or kind)
            if kind.lower() == "basic" and rest == HIDDEN:
                sign_in({"flow": "basic", "username": HIDDEN, "password": HIDDEN})
            elif kind.lower() == "basic" and rest:
                try:
                    name, _, password = base64.b64decode(rest, validate=True).decode("utf-8").partition(":")
                except (binascii.Error, ValueError) as exc:
                    raise CurlError("the Basic sign-in in this command cannot be read") from exc
                secrets.append(password)
                sign_in({"flow": "basic", "username": name, "password": password})
            elif kind.lower() == "bearer" and rest:
                sign_in({"flow": "bearer_token", "token": rest})
                notes.append("This token may end soon. For daily runs, ask the API's team for a client id and "
                             "secret, or an API key.")
            else:
                sign_in({"flow": "api_key", "name": key, "value": val, "in": "header"})
        elif looks_secret(key):
            secrets.append(val)
            sign_in({"flow": "api_key", "name": key, "value": val, "in": "header"})
        elif low in PLAIN_HEADERS or low.startswith(BROWSER_HEADERS):
            continue
        elif val:
            kept[key] = val
    params: dict[str, Any] = {}

    def add(name: str, raw: Any) -> None:
        if looks_secret(name):
            secrets.append(str(raw))
            sign_in({"flow": "api_key", "name": name, "value": str(raw), "in": "query"})
        else:
            params[name] = raw if isinstance(raw, (bool, int)) else _value(str(raw))

    for name, raw in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
        add(name, raw)
    method = method or ("POST" if data and not get_flag else "GET")
    if method not in ("GET", "POST"):
        raise CurlError(f"this command uses {method}, which changes data. PRISM only reads. Paste a command that "
                        "gets records")
    for chunk in data:
        try:
            body = json.loads(chunk)
        except ValueError:
            for name, raw in urllib.parse.parse_qsl(chunk, keep_blank_values=True):
                add(name, raw)
            continue
        if not isinstance(body, dict):
            raise CurlError("the body of this call is not a JSON object, so PRISM cannot fill in the form")
        for name, raw in _flat(body):
            if isinstance(raw, (list, dict)) or raw is None:
                notes.append(f"PRISM left out {name}: only single values can be sent.")
            else:
                add(name, raw)
    host = parsed.hostname or ""
    port = f":{parsed.port}" if parsed.port else ""
    connection = Connection(base_url=f"{parsed.scheme}://{host}{port}", flow=auth.pop("flow", "none"), auth=auth)
    try:
        connection.check()
    except ConnectionInvalid as exc:
        raise CurlError(str(exc)) from exc
    if connection.flow == "none":
        notes.append("There is no sign-in in this command. If the API needs one, add it on the connection.")
    paging, window = _paging(params), _window(params)
    request = {"method": method, "path": parsed.path or "/", "params": params, "headers": kept}
    clean += ["-X", method] if method != "GET" else []
    shown = parsed._replace(netloc=f"{host}{port}", query=_clean_pairs(parsed.query))
    clean.append(shlex.quote(urllib.parse.urlunparse(shown)))
    if user:
        clean.append(f"-u {shlex.quote(user.partition(':')[0] + ':' + HIDDEN)}")
    clean += [f"-H {shlex.quote(f'{k}: {_clean_header(k, v)}')}" for k, v in headers if k.lower() not in PLAIN_HEADERS]
    clean += ["-G"] if get_flag else []
    clean += [f"-d {shlex.quote(_clean_body(d))}" for d in data]
    return CurlRead(connection, request, paging, window, _hide(" ".join(clean), secrets), notes,
                    hidden=any(HIDDEN in v for v in connection.auth.values()))


# The cleaned command is written again from its parts, so no way of writing a key can slip through.

def _clean_header(name: str, value: str) -> str:
    if name.lower() == "authorization":
        kind, _, rest = value.partition(" ")
        return f"{kind} {HIDDEN}" if rest.strip() else HIDDEN
    return HIDDEN if looks_secret(name) else value


def _clean_pairs(query: str) -> str:
    return "&".join(f"{urllib.parse.quote(n)}={HIDDEN if looks_secret(n) else urllib.parse.quote(v, safe=':,/')}"
                    for n, v in urllib.parse.parse_qsl(query, keep_blank_values=True))


def _clean_body(text: str) -> str:
    def hide(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: HIDDEN if looks_secret(k) else hide(v) for k, v in value.items()}
        return [hide(v) for v in value] if isinstance(value, list) else value

    try:
        return json.dumps(hide(json.loads(text)), ensure_ascii=False)
    except ValueError:
        return _clean_pairs(text)


def _hide(text: str, secrets: list[str]) -> str:
    """A second look, for a key that is also somewhere else in the command. A very short one is left to the parts."""
    for value in sorted({s for s in secrets if len(s) >= 6 and s != HIDDEN}, key=len, reverse=True):
        for form in {value, urllib.parse.quote(value, safe=""), urllib.parse.quote_plus(value)}:
            text = text.replace(form, HIDDEN)
    return text


def _flat(body: dict[str, Any], prefix: str = "") -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    for name, value in body.items():
        if isinstance(value, dict) and value:
            out += _flat(value, f"{prefix}{name}.")
        else:
            out.append((f"{prefix}{name}", str(value) if isinstance(value, float) else value))
    return out


def _paging(params: dict[str, Any]) -> dict[str, Any] | None:
    """Take the paging parameters out of params, when their names say what they are."""
    by_name = {_squash(n): n for n in params}
    size = next((by_name[n] for n in by_name if n in SIZE_NAMES and isinstance(params[by_name[n]], int)
                 and params[by_name[n]] > 0), None)
    for style, names in (("cursor", CURSOR_NAMES), ("page_number", PAGE_NAMES), ("offset", OFFSET_NAMES)):
        param = next((by_name[n] for n in by_name if n in names and not _time_format(str(params[by_name[n]]))), None)
        if param is None:
            continue
        value = params.pop(param)
        out: dict[str, Any] = {"style": style, "param": param}
        if style == "page_number" and value == 0:
            out["first_page"] = 0
        if size:
            out.update(size_param=size, size=params.pop(size))
        return out
    return {"size_param": size, "size": params.pop(size)} if size else None


def _window(params: dict[str, Any]) -> dict[str, Any] | None:
    """Take a from and to pair out of params, when the values are dates or times."""
    timed = {n: f for n, v in params.items() if not isinstance(v, bool) and (f := _time_format(str(v)))}
    low = next((n for n in timed if FROM_NAMES.search(_squash(n)) and not TO_NAMES.search(_squash(n))), None) \
        or next((n for n in timed if FROM_NAMES.search(_squash(n))), None)
    if low is None:
        return None
    high = next((n for n in timed if n != low and TO_NAMES.search(_squash(n))), None)
    kind = "changed_since" if CHANGED.search(_squash(low)) else "date_range"
    out = {"kind": kind, "from_param": low, "to_param": high, "format": timed[low]}
    for n in (low, high):
        if n:
            params.pop(n)
    return out
