"""One installation per active Hermes profile. No key, grant or user ID in this file."""
import fcntl
import hashlib
import json
import os
import re
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID, uuid4

from hermes_constants import get_hermes_home

from . import deployment, device


def key_tag(record, key):
    # Detect an accidental override by another installation, even for the same account.
    return hashlib.sha256((record.installation + "\n" + key).encode()).hexdigest()


def milliseconds(moment):
    delta = moment.astimezone(timezone.utc) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 1000 + delta.microseconds // 1000


def utc_now():
    return datetime.now(timezone.utc)


def annual_expiration(moment):
    if moment.tzinfo is None:
        raise ValueError("UTC offset required")
    utc = moment.astimezone(timezone.utc)
    if (utc.month, utc.day) == (2, 29):
        utc = utc.replace(day=28)
    return milliseconds(utc.replace(year=utc.year + 1))


@dataclass(frozen=True)
class State:
    installation: str
    issuer: str
    core: str
    phase: str = "new"
    owner: str = ""
    key_tag: str = ""
    expiry: int = 0
    attempt: int = 0
    pending_write: str = ""
    # Non-secret reservation for one realm and one journal. Never discard it on sign-out.
    provisioning: dict | None = None
    memory_seen: bool = False
    # Only explicit per-space HTTP 403s that have not yet propagated to MCP.
    # Opaque, installation-bound markers, never a second copy of the user's choices.
    denied: tuple[str, ...] = ()

    def denial(self, rid):
        return hashlib.sha256(f"{self.installation}/{self.owner}/{rid}".encode()).hexdigest()

    @property
    def label(self):
        return f"Hermes – Onto {self.installation[:12]} ({self.attempt})"

    def current(self):
        if (self.phase in ("saved", "connected", "paused", "unavailable")
                and self.expiry <= milliseconds(utc_now())):
            return replace(self, phase="expired")
        return self


class DeploymentMismatch(ValueError):
    """Do not read or transfer credentials across deployments."""


def directory():
    if not device.profile_ok():
        raise DeploymentMismatch()
    return Path(get_hermes_home()) / "onto-memory"


def profile_tag():
    # A copied profile must never silently reuse the original installation key.
    profile = directory().parent.resolve()
    stat = profile.stat()
    return hashlib.sha256(os.fsencode(profile) + f"/{stat.st_ino}".encode()).hexdigest()


def read():
    path = directory() / "connection.json"
    try:
        data = path.read_text(encoding="utf8")
    except FileNotFoundError:
        return None
    fields = json.loads(data)
    if fields.pop("profile_tag", None) != profile_tag():
        raise DeploymentMismatch()
    if fields.get("issuer") != deployment.ISSUER or fields.get("core") != deployment.CORE:
        raise DeploymentMismatch()
    denied = fields.pop("denied", [])
    if not isinstance(denied, list) or not all(re.fullmatch(r"[0-9a-f]{64}", v) for v in denied):
        raise ValueError("Invalid denial markers")
    state = State(**fields, denied=tuple(denied))
    if type(state.memory_seen) is not bool:
        raise ValueError("Invalid memory history flag")
    if "provisioning" in fields:
        plan = state.provisioning
        if (not isinstance(plan, dict) or set(plan) - {"version"} != {"scope", "marker", "realm", "journal", "submitted"}
                or type(plan.get("version", 1)) is not int or plan.get("version", 1) not in (1, 2)
                or not re.fullmatch(r"[0-9a-f]{64}", plan["scope"])
                or any(str(UUID(plan[k])) != plan[k] for k in ("marker", "journal"))
                or (plan["realm"] and str(UUID(plan["realm"])) != plan["realm"])
                or type(plan["submitted"]) is not bool or not isinstance(plan["realm"], str)
                or (plan["submitted"] and not plan["realm"])):
            raise ValueError("Invalid personal memory reservation")
    if (not isinstance(state.pending_write, str)
            or (state.pending_write and str(UUID(state.pending_write)) != state.pending_write)
            or str(UUID(state.installation)) != state.installation
            or state.phase not in {"new", "pending", "saved", "connected", "paused", "unavailable",
                                   "expired", "revoked", "mismatch"}
            or (state.phase in ("saved", "connected", "unavailable", "paused", "expired", "mismatch")
                and not re.fullmatch(r"[0-9a-f]{64}", state.key_tag))
            or type(state.expiry) is not int or type(state.attempt) is not int
            or state.attempt < 0 or (state.phase == "new" and (state.attempt or state.owner))
            or (state.phase != "new" and
                (not re.fullmatch(r"[0-9a-f]{64}", state.owner) or state.expiry <= 0 or state.attempt < 1))):
        raise ValueError("Invalid installation state")
    return state.current()


def write(state):
    folder = directory()
    with NamedTemporaryFile(mode="w", dir=folder, encoding="utf8", delete=False) as f:
        data = asdict(state)
        data["profile_tag"] = profile_tag()
        if not state.memory_seen:
            del data["memory_seen"]
        if state.provisioning is None:
            del data["provisioning"]
        if not state.pending_write:
            del data["pending_write"]
        if not state.denied:
            del data["denied"]
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, folder / "connection.json")
    fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return state


@contextmanager
def exclusive():
    """Serialize setup and key verification. Hold the lock through the entire exchange."""
    folder = directory()
    folder.mkdir(mode=0o700, exist_ok=True)
    with (folder / "connection.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def new_installation():
    return write(State(str(uuid4()), deployment.ISSUER, deployment.CORE))
