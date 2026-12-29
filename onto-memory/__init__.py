"""Onto Memory connection, attention commands and personal long-term memory."""
import hashlib
import json
import re
from dataclasses import replace
from uuid import UUID

import httpx
from agent.memory_provider import MemoryProvider
from agent.secret_scope import get_secret
from hermes_cli.config import require_env_writable, save_config, save_env_value
from hermes_cli.plugin_provider_requests import credentialed_provider_request

from . import attention, device, personal, space_catalog, state
from .deployment import CORE, KEY_ENV, OAUTH_ID
from .state import key_tag

CURRENT = CORE + "/user/v2/current"
SETUP = "hermes memory setup onto-memory"
MESSAGES = {
    "new": f"Run {SETUP} from a private terminal to connect.",
    "unattended": "Sign-in requires an interactive private terminal.",
    "failed": "Sign-in failed. No key requested.",
    "unsupported": "This host lacks plugin Device Grant. No key requested. See VPS Preview in the plugin README or use a local desktop.",
    "denied": "Consent declined. No key requested.",
    "timed-out": "Sign-in link expired. No key requested.",
    "cancelled": "Sign-in cancelled. No key requested.",
    "incomplete": "A complete verification link is required. No key requested.",
    "client": "Check the declared public client in this profile.",
    "busy": "Another setup or verification is in progress.",
    "deployment": "Profile or endpoint mismatch. Stop and use a separate profile for this deployment.",
    "invalid": "Check installation state and keys in Onto account settings before reconnecting.",
    "pending": "A key may already exist. Check and revoke the matching key in Onto account settings "
               "before a new sign-in. No automatic retry.",
    "paused": "Access paused after HTTP 401. Check the key in Onto and rerun setup to verify it.",
    "expired": f"Key expired. Run {SETUP} to give fresh consent.",
    "revoked": f"Revocation confirmed. Run {SETUP} to give fresh consent.",
    "unavailable": "Service unavailable or invalid response. Retrying a read uses the saved key.",
    "foreign": "Key does not match this installation. Check the active profile before reconnecting.",
    "mismatch": "Account mismatch. Access stopped. Check the installation in Onto.",
    "saved": "Key saved. Verification is pending.",
    "connected": "Connected at last verification.",
    "userinfo": "Could not verify the signed-in account. No key requested.",
}


def canonical(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("Invalid identifier")
    return value


def owner_tag(subject):
    return hashlib.sha256((device.ISSUER + "\n" + canonical(subject)).encode()).hexdigest()


def unique_fields(pairs):
    result = {}
    for field, value in pairs:
        if field in result:
            raise ValueError("Duplicate JSON field")
        result[field] = value
    return result


def decode(body):
    return json.loads(body.decode("utf-8"), object_pairs_hook=unique_fields)


def issue(record):
    """Never reuse an old OAuth session. Caller holds the profile lock and just obtained consent."""
    if record.phase not in ("new", "revoked", "expired") or record != state.read():
        return "pending"
    try:
        info = credentialed_provider_request(OAUTH_ID, "GET", device.ISSUER + "/protocol/openid-connect/userinfo",
                                            timeout=10)
        if info.status != 200:
            return "userinfo"
        account = decode(info.body)
        subject = canonical(account["sub"])
        tag = owner_tag(subject)
        if account.get("iss", device.ISSUER) != device.ISSUER or (record.owner and record.owner != tag):
            return "userinfo"
    except Exception:
        return "userinfo"

    # Persist an irreversible reservation before the non-idempotent call. A crash
    # before or after dispatch takes the same conservative recovery path.
    attempt = state.write(replace(record, phase="pending", owner=tag, key_tag="", attempt=record.attempt + 1,
                                  expiry=state.annual_expiration(state.utc_now())))
    try:
        response = credentialed_provider_request(
            OAUTH_ID, "POST", device.ISSUER + "/api-key/" + subject,
            json={"name": attempt.label, "expiration": attempt.expiry}, timeout=15)
        if response.status != 200:
            return "pending"
        result = decode(response.body)
        if (result["name"] != attempt.label or type(result["expiration"]) is not int
                or result["expiration"] != attempt.expiry):
            return "pending"
        key = result["apiKey"]
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9._~-]{32,4096}", key):
            return "pending"
        save_env_value(KEY_ENV, key)
        if get_secret(KEY_ENV) != key:
            return "pending"
        state.write(replace(attempt, phase="saved", key_tag=key_tag(attempt, key)))
        return "saved"
    except (Exception, KeyboardInterrupt):
        return "pending"


class OntoMemory(MemoryProvider):
    name = "onto-memory"

    def __init__(self):
        self.realm_ids = frozenset()
        self.catalog_ready = False
        self.status = "new"
        self.session = None

    def get_tool_schemas(self):
        return personal.schemas()

    def system_prompt_block(self):
        session = self.session
        return session.prompt() if session else ""

    def handle_tool_call(self, tool_name, args, **kwargs):
        return personal.result(self.session, tool_name, args, kwargs)

    def _end_reads(self):
        session = self.session
        if session is not None:
            session.directory.close()

    def on_turn_start(self, turn_number, message, **kwargs):
        # A cancelled turn may not have reached sync_turn.
        self._end_reads()

    def sync_turn(self, user_content, assistant_content, *, session_id="", **kwargs):
        self._end_reads()

    def on_session_switch(self, new_session_id, **kwargs):
        self._end_reads()

    def on_session_end(self, messages):
        self._end_reads()

    def shutdown(self):
        session, self.session = self.session, None
        if session is not None:
            session.directory.close()

    def _local_status(self):
        try:
            record = state.read()
            key = get_secret(KEY_ENV)
            if record is None or record.phase == "new":
                return "invalid" if key else "new"
            if key and record.key_tag and key_tag(record, key) != record.key_tag:
                return "foreign"
            if not key and record.phase in ("saved", "connected", "unavailable", "paused"):
                return "pending"
            return record.phase
        except state.DeploymentMismatch:
            return "deployment"
        except Exception:
            return "invalid"

    def get_status_config(self, provider_config):
        status = self._local_status()
        result = {"connection": MESSAGES[status]}
        if status in {"pending", "paused", "mismatch"}:
            record = state.read()
            if record:
                result["key name"] = record.label
        if status == "connected":
            try:
                result["selected spaces"] = len(attention.selection(state.read(), provider_config))
            except (ValueError, TypeError, AttributeError):
                result["selected spaces"] = "Check attention settings"
            result["attention"] = "hermes onto-memory attention show"
        return result

    def is_available(self):
        return self._local_status() in ("saved", "connected", "unavailable")

    def unavailable_reason(self):
        return MESSAGES[self._local_status()]

    def _verify(self, record):
        self.realm_ids = frozenset()
        self.catalog_ready = False
        key = get_secret(KEY_ENV)
        if not key:
            return "pending"
        if key_tag(record, key) != record.key_tag:
            return "foreign"
        try:
            with httpx.Client(follow_redirects=False, timeout=10) as client:
                response = client.get(CURRENT, headers={"X-API-Key": key})
            if response.status_code == 401:
                outcome = "paused"
            elif response.status_code != 200:
                outcome = "unavailable"
            else:
                user = decode(response.content)
                if owner_tag(user["name"]) != record.owner:
                    outcome = "mismatch"
                else:
                    # Core only establishes the owner. MCP is the sole space catalog.
                    outcome = "connected"
                    try:
                        record, spaces = attention.visible(record, key)
                    except space_catalog.CatalogError:
                        pass  # Keep a valid connection, but never fall back to stale memberships.
                    else:
                        self.realm_ids = frozenset(spaces)
                        self.catalog_ready = True
        except Exception:
            outcome = "unavailable"
        if record.phase != outcome:
            state.write(replace(record, phase=outcome))
        return outcome

    @property
    def active_realm_ids(self):
        """Resolve again at use time, including changes made by another Hermes process."""
        if self.status not in ("connected", "new"):
            return frozenset()
        try:
            with state.exclusive():
                _, zone = attention.current(state.read())
                return zone.active
        except Exception:
            return frozenset()

    def initialize(self, session_id, **kwargs):
        """Background path. No OAuth, interactive input, reminders or key issuance."""
        self.refresh(session_context=kwargs)

    def refresh(self, *, session_context=None):
        if session_context is not None:
            self.shutdown()
        else:
            self._end_reads()
        self.realm_ids = frozenset()
        self.catalog_ready = False
        try:
            with state.exclusive():
                record = state.read()
                self.status = self._local_status()
                if self.status in ("saved", "connected", "unavailable"):
                    self.status = self._verify(record)
                    if self.catalog_ready and session_context and personal.local_context(session_context):
                        try:
                            record = state.read()
                            target = personal.destination(record)
                            if target and target.realm in self.realm_ids:
                                self.session = personal.Session(record, target, session_context)
                        except Exception:
                            self.session = None
        except BlockingIOError:
            self.status = "busy"
        except Exception:
            self.status = "invalid"
            self.realm_ids = frozenset()
        return self.realm_ids

    def realm_forbidden(self, realm_id):
        """An explicit 403 takes precedence over a stale list from the server."""
        self._end_reads()
        rid = canonical(realm_id)
        try:
            with state.exclusive():
                record = state.read()
                if record and record.phase == "connected":
                    markers = set(record.denied) | {record.denial(rid)}
                    state.write(replace(record, denied=tuple(sorted(markers))))
        except Exception:
            self.status = "invalid"
            self.catalog_ready = False
            self.realm_ids = frozenset()
            return self.realm_ids
        return self.refresh()

    def _setup(self, config):
        record = state.read()
        status = self._local_status()
        if status in ("invalid", "foreign", "deployment"):
            return status
        if not record:
            record = state.new_installation()
        if status in ("saved", "connected", "unavailable", "paused"):
            status = self._verify(record)
            if status == "connected":
                return self._activate(config)
            if status != "paused":
                return status
        if status in ("pending", "paused", "mismatch"):
            print(MESSAGES[status], record.label)
            if input("Have you verified in Onto that this key is revoked or absent? [y/N] ").lower() != "y":
                return status
            record = state.write(replace(record, phase="revoked"))
        if record.phase in ("expired", "revoked"):
            print(MESSAGES[record.phase])
        mode = device.select_mode()
        if mode == "device" and not device.device_supported():
            return "unsupported"
        client = device.client_for(mode)
        if get_secret(device.CLIENT_ENV) not in (None, "", client):
            return "client"
        require_env_writable(KEY_ENV, "set")
        # A launch-only value cannot reach the sanitized CLI child. Persist the
        # public ID even when the parent happens to see the same value.
        require_env_writable(device.CLIENT_ENV, "set")
        save_env_value(device.CLIENT_ENV, client)
        if get_secret(device.CLIENT_ENV) != client:
            return "client"
        result = device.sign_in(mode)
        if result != "approved":
            return result
        try:
            result = issue(record)
        finally:
            if not device.sign_out():
                print(f"Check OAuth sign-out with hermes auth status {device.TARGET}.")
        if result == "saved":
            result = self._verify(state.read())
            if result == "connected":
                return self._activate(config)
        return result

    def _activate(self, config):
        # Dedicated profile only. Leave the memory toolset available for this provider.
        config["memory"].update(provider=self.name, memory_enabled=False,
                                user_profile_enabled=False, nudge_interval=0)
        save_config(config)
        return "connected"

    def post_setup(self, hermes_home, config):
        if not device.profile_ok():
            print(MESSAGES["deployment"])
            return
        if not device.attended():
            print(MESSAGES["unattended"])
            return
        try:
            with state.exclusive():
                self.status = self._setup(config)
                print(MESSAGES[self.status])
                if self.status == "pending":
                    print("Installation:", state.read().label)
                if self.status == "connected":
                    if self.catalog_ready:
                        print("Accessible spaces:", len(self.realm_ids))
                    else:
                        print("MCP unavailable. Attention is paused. Your selection is unchanged.")
                    print("Attention settings: hermes onto-memory attention show")
                    if self.catalog_ready:
                        personal.configure()
                    else:
                        print("Personal memory setup deferred. Retry setup when MCP is available.")
                    print("Built-in memory and user profile are off in this profile.")
        except state.DeploymentMismatch:
            print(MESSAGES["deployment"])
        except BlockingIOError:
            print(MESSAGES["busy"])
        except (Exception, KeyboardInterrupt):
            print(MESSAGES["invalid"])


def register(ctx):
    ctx.register_memory_provider(OntoMemory())
    ctx.register_command("onto", handler=attention.slash, description="Зона внимания Онто",
                         args_hint="показать | выбрать | добавить | исключить | очистить")
