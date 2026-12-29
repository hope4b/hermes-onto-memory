"""Read the Onto MCP space directory. Reuse only transport, never permissions or results."""
import hashlib
import json
import re
from contextlib import suppress
from dataclasses import dataclass
from threading import Lock
from time import monotonic
from uuid import UUID

import httpx
from agent.secret_scope import get_secret

from .deployment import ISSUER, KEY_ENV, MCP_URL, NAME, VERSION

_RESOURCE = "onto://spaces"
_PROTOCOL = "2025-06-18"
_MAX_BYTES = 2 * 1024 * 1024
_MAX_ROWS = 10000
_EVENT_END = re.compile(rb"\r?\n\r?\n")


@dataclass(frozen=True)
class Space:
    id: str
    name: str
    description: str = ""


class CatalogError(RuntimeError):
    """Only a complete and valid response can change the active zone."""


def _require(ok):
    if not ok:
        raise CatalogError()


def _unique(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result)
        result[key] = value
    return result


def _constant(_value):
    raise CatalogError()


def _decode(text):
    return json.loads(text, object_pairs_hook=_unique, parse_constant=_constant)


def _label(value, limit):
    _require(isinstance(value, str) and len(value) <= limit)
    # Directory metadata goes to a terminal. Never interpret control sequences.
    _require(all(c.isprintable() or c in "\n\r\t" for c in value))
    return " ".join(value.split())


def _spaces(result):
    contents = result["contents"]
    _require(isinstance(contents, list) and len(contents) == 1)
    part = contents[0]
    _require(part["uri"] == _RESOURCE and "blob" not in part and isinstance(part["text"], str))
    rows = _decode(part["text"])
    _require(isinstance(rows, list) and len(rows) <= _MAX_ROWS)
    spaces = {}
    for row in rows:
        _require(isinstance(row, dict) and row.keys() <= {"id", "name", "description", "comment"})
        uid = row["id"]
        _require(isinstance(uid, str) and str(UUID(uid)) == uid)
        name = "" if row.get("name") in (None, "N/A") else _label(row["name"], 1024)
        # Today's MCP emits only id and name. Never retrieve a declaration to fill a gap.
        descriptions = {_label(row[k], 8192) for k in ("description", "comment") if row.get(k) is not None}
        _require(len(descriptions) <= 1)
        space = Space(uid, name, next(iter(descriptions), ""))
        _require(spaces.setdefault(uid, space) == space)
    return spaces


def _message(response, deadline):
    mime = response.headers["content-type"].partition(";")[0].strip().lower()
    _require(mime in ("application/json", "text/event-stream"))
    _require(response.headers.get("content-encoding", "identity").lower() == "identity")
    block = bytearray()
    size = 0
    for chunk in response.iter_bytes():
        size += len(chunk)
        _require(size <= _MAX_BYTES and monotonic() <= deadline)
        start = max(0, len(block) - 3)
        block.extend(chunk)
        if mime == "text/event-stream":
            # A stream can stay open after the reply. Ignore keepalives and empty priming events.
            while match := _EVENT_END.search(block, start):
                event = bytes(block[:match.start()]).decode("utf-8")
                del block[:match.end()]
                start = 0
                data = "\n".join(line[5:].lstrip(" ") for line in event.split("\n") if line.startswith("data:"))
                if data.strip():
                    return _decode(data)
    _require(mime == "application/json")
    return _decode(block.decode("utf-8"))


def _post(client, key, method, params, ident, deadline):
    _require(monotonic() < deadline)
    request = {"jsonrpc": "2.0", "method": method, "params": params}
    if ident is not None:
        request["id"] = ident
    client.cookies.clear()
    with client.stream("POST", MCP_URL, headers={"X-API-Key": key}, json=request) as response:
        if ident is None:
            _require(response.status_code == 202)
            return
        _require(response.status_code == 200)
        message = _message(response, deadline)
        _require(message["jsonrpc"] == "2.0" and type(message["id"]) is int and message["id"] == ident)
        _require("error" not in message and "method" not in message)
        result = message["result"]
        _require(isinstance(result, dict) and "nextCursor" not in result and not result.get("isError"))
        return result, response.headers.get("Mcp-Session-Id")


def _initialize(client, key, deadline):
    init, session = _post(client, key, "initialize", {
        "protocolVersion": _PROTOCOL, "capabilities": {},
        "clientInfo": {"name": NAME, "version": VERSION},
    }, 1, deadline)
    version = init["protocolVersion"]
    _require(version in (_PROTOCOL, "2025-11-25") and isinstance(init["capabilities"]["resources"], dict))
    client.headers["MCP-Protocol-Version"] = version
    if session is not None:
        _require(0 < len(session) <= 256 and "," not in session and key not in session
                 and all("!" <= c <= "~" for c in session))
        client.headers["Mcp-Session-Id"] = session
    _post(client, key, "notifications/initialized", {}, None, deadline)


def _fingerprint(key):
    _require(isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9._~-]{1,4096}", key))
    return hashlib.sha256(key.encode()).digest()


class TurnDirectory:
    """One MCP transport for a turn's reads. No saved API key, response or generator frame."""

    def __init__(self):
        self._lock = Lock()
        self._client = None
        self._key_digest = None
        self._since = 0
        self._ident = 1

    def _finish(self, key=None):
        client, self._client = self._client, None
        fingerprint, self._key_digest = self._key_digest, None
        if client is None:
            return
        try:
            if "Mcp-Session-Id" not in client.headers:
                return
            # A delayed Hermes hook may run after a credential or profile change.
            if key is None:
                key = get_secret(KEY_ENV)
            if _fingerprint(key) == fingerprint:
                client.cookies.clear()
                with client.stream("DELETE", MCP_URL, headers={"X-API-Key": key}, timeout=4) as response:
                    _require(response.status_code in (200, 202, 204, 405))
        finally:
            client.close()

    def close(self):
        """Always discard local state. A failed remote teardown cannot be retried safely."""
        with self._lock, suppress(Exception):
            self._finish()

    def _read(self, key):
        _require(MCP_URL.startswith("https://") and MCP_URL == ISSUER.removesuffix("/realms/onto") + "/mcp")
        fingerprint = _fingerprint(key)
        now = monotonic()
        if self._client is not None:
            _require(self._key_digest == fingerprint)
            if now - self._since >= 60:
                self._finish(key)
        deadline = monotonic() + 20
        if self._client is None:
            headers = {"Accept": "application/json, text/event-stream", "Accept-Encoding": "identity",
                       "Cache-Control": "no-store, no-cache"}
            self._client = httpx.Client(headers=headers, follow_redirects=False, timeout=10)
            self._key_digest = fingerprint
            self._since = now
            self._ident = 1
            _initialize(self._client, key, deadline)
        self._ident += 1
        result, echoed = _post(self._client, key, "resources/read", {"uri": _RESOURCE}, self._ident, deadline)
        self._client.cookies.clear()
        _require(echoed is None or echoed == self._client.headers.get("Mcp-Session-Id"))
        spaces = _spaces(result)
        _require(all(key not in s.name and key not in s.description for s in spaces.values()))
        return spaces

    def fetch(self, key: str, *, keep_open=True) -> dict[str, Space]:
        with self._lock:
            try:
                spaces = self._read(key)
                if not keep_open:
                    self._finish(key)
                return spaces
            except BaseException as error:
                # Also disconnect on cancellation, but preserve the interruption.
                with suppress(Exception):
                    self._finish(key)
                if not isinstance(error, Exception):
                    raise
        raise CatalogError("Onto MCP directory unavailable.")


def fetch(key: str) -> dict[str, Space]:
    """Setup, settings and writes always use an independent one-shot session."""
    return TurnDirectory().fetch(key, keep_open=False)
