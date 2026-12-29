"""Personal memory on Core. This module never accepts a URL or a target from a model."""
from dataclasses import replace
from uuid import UUID, uuid4

import httpx
from agent.secret_scope import get_secret

from . import state
from .deployment import CORE, KEY_ENV
from .space_catalog import _decode


class MemoryErrorResponse(Exception):
    """Do not propagate request data or server error messages into a tool result."""


def require(condition):
    if not condition:
        raise MemoryErrorResponse()


def identifier(raw):
    require(isinstance(raw, str) and str(UUID(raw)) == raw)
    return raw


def text(value, limit):
    require(isinstance(value, str) and value.strip() and len(value) <= limit
            and all(c.isprintable() or c in "\n\r\t" for c in value))
    return value


def core(record, path, payload=None, *, optional=False, realm=None):
    key = get_secret(KEY_ENV)
    require(record == state.read() and record.phase == "connected"
            and key and state.key_tag(record, key) == record.key_tag)
    url = CORE + path
    headers = {"X-API-Key": key, "Accept": "application/json", "Accept-Encoding": "identity"}
    with httpx.stream("GET" if payload is None else "POST", url, headers=headers, json=payload,
                      timeout=15, follow_redirects=False) as response:
        if response.status_code == 401:
            state.write(replace(record, phase="paused"))
        if response.status_code == 403 and realm:
            markers = {*record.denied, record.denial(realm)}
            state.write(replace(record, denied=tuple(sorted(markers))))
        if response.status_code == 404 and optional:
            return None
        require(response.status_code == 200 and
                response.headers.get("content-type", "").split(";")[0].strip() == "application/json")
        data = bytearray()
        for chunk in response.iter_bytes():
            require(len(data) + len(chunk) <= 2 * 1024 * 1024)
            data.extend(chunk)
    require(key.encode() not in data)
    result = _decode(data.decode("utf-8"))
    require(result is not None)
    return result


def current(record):
    from . import owner_tag
    user = core(record, "/user/v2/current")
    require(owner_tag(user["name"]) == record.owner and identifier(user["id"]))
    require(isinstance(user.get("userRealmsRoles"), list))
    return user


def require_private(record, realm):
    realm = identifier(realm)
    user = current(record)
    roles = [r["roleName"] for r in user["userRealmsRoles"] if r["realmId"] == realm]
    require(roles == ["OWNER"])
    prefix = "/realm/" + realm
    # A denied membership check blocks this operation. It does not prove loss
    # of the space in MCP, e.g. a temporary loss of the owner's privileges.
    require(core(record, prefix + "/invite")["invites"] == [])
    members = core(record, prefix + "/user/all")["users"]
    require(isinstance(members, list) and len(members) == 1 and members[0]["userId"] == user["id"]
            and members[0]["role"] == "OWNER")
    return user


class Journal:
    """Single owner and realm, under state.exclusive. No redirects, cookies or bearer."""
    def __init__(self, record, realm):
        self.record = record
        self.realm = identifier(realm)

    def request(self, path, payload=None, *, optional=False):
        # Check membership immediately before every read and write, including snapshot and journal pages.
        user = require_private(self.record, self.realm)
        if self.record.provisioning:
            from .provision import guard_binding
            guard_binding(self.record, self.realm, user)
        return core(self.record, "/realm/" + self.realm + path, payload, optional=optional, realm=self.realm)

    def snapshot(self, path):
        # Resolve the current accepted revision, never a supplied draft ID or the entire dossier.
        item = self.request("/agent-memory/artifact/path", {"artifact_path": path}, optional=True)
        if item is None:
            return ""
        require(item["realm_id"] == self.realm and item["artifact_path"] == path
                and item["status"] == "accepted" and isinstance(item["body"], str))
        body = _decode(item["body"])
        return text(body["snapshot"], 2000)

    def recall(self, query):
        data = self.request("/search", {"query": text(query, 512), "sources": ["agent_memory_record"], "limit": 5})
        items = data["items"]
        require(data.get("realm_id", self.realm) == self.realm and isinstance(items, list) and len(items) <= 5)
        result = []
        for item in items:
            require(item["source"] == "agent_memory_record" and item["truncated"] is False
                    and item.get("realm_id", self.realm) == self.realm
                    and item.get("realmId", self.realm) == self.realm)
            result.append(text(item["content"], 128000))
        return result

    def page(self, entity, first, size):
        page = self.request(f"/entity/{identifier(entity)}/agent-memory?first={first}&offset={size}")
        require(type(page["total"]) is int and page["total"] >= 0 and isinstance(page["items"], list)
                and page["first"] == first and page["offset"] == size
                and len(page["items"]) == min(max(0, page["total"] - first), size))
        return page

    def remember(self, entity, content):
        # Core source_ref is for correlation, not server-side idempotency. Reserve before POST.
        content = text(content, 2000).strip()
        require(not self.record.pending_write)
        start = self.page(entity, 0, 1)["total"]
        operation = str(uuid4())
        fields = {"memory_kind": "personal_fact", "title": "Hermes", "summary": content[:160],
                  "body": content, "reality": "as_is", "status": "accepted", "author_kind": "agent",
                  "source_kind": "tool", "source_ref": "hermes:" + operation,
                  "source_context": {"component": "onto_remember"},
                  "targets": [{"target_kind": "entity", "target_id": entity, "role": "primary"}]}
        self.record = state.write(replace(self.record, pending_write=operation))
        created = self.request("/agent-memory", fields)
        wanted = {"realm_id": self.realm, "id": identifier(created["id"]),
                  **{k: fields[k] for k in ("body", "status", "source_ref", "targets")}}
        require(all(created.get(k) == v for k, v in wanted.items()))
        # Core's object journal is ordered by creation time. Concurrent appends can interleave.
        rows = self.page(entity, start, 10)["items"]
        require(sum(all(row.get(k) == v for k, v in wanted.items()) for row in rows) == 1)
        self.record = state.write(replace(self.record, pending_write=""))

