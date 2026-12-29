"""Offline regression checks. Run in the target Hermes Python environment."""
from dataclasses import replace
import importlib
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4


def check_legacy():
    provision = importlib.import_module("onto-memory.provision")
    journal = importlib.import_module("onto-memory.journal")
    realm, uid, token = (str(uuid4()) for _ in range(3))
    marker = provision.PREFIX + token
    row = dict(uuid=uid, comment=marker, realm={"uuid": realm})
    record = object()
    zone = SimpleNamespace(spaces={realm: SimpleNamespace(name="Space")})
    valid = {"data": {"entity": [row]}}
    rest = {"result": dict(row, name="Old journal")}
    with (patch.object(provision, "core", side_effect=[valid, rest]) as request,
          patch.object(provision, "require_private") as private):
        found, = provision.candidates(record, zone, {realm: marker})
        assert found.version == 1 and found.journal == uid
        private.assert_called_once_with(record, realm)
        graphql, verify = request.call_args_list
        assert graphql.args[:2] == (record, "/graphql")
        assert graphql.args[2]["variables"] == {"realm": realm, "marker": marker}
        query = "".join(graphql.args[2]["query"].split())
        assert "entity(filter:{realm:{uuid:$realm},comment:$marker},first:2)" in query
        assert verify.args == (record, f"/realm/{realm}/entity/{uid}") and verify.kwargs == {"realm": realm}
    bad = [None, {}, {"data": {}}, {"data": None}, dict(valid, errors=[{"message": "partial"}])]
    bad.extend({"data": {"entity": rows}} for rows in (
        None, {}, [], [row, row], [row, dict(row, uuid=str(uuid4()))], [None],
        [dict(row, realm={"uuid": str(uuid4())})], [dict(row, comment="different")],
        [dict(row, uuid="broken")], [dict(row, realm=None)]))
    for reply in bad:
        with patch.object(provision, "core", return_value=reply):
            try:
                provision.legacy_id(record, realm, marker)
            except (journal.MemoryErrorResponse, ValueError):
                continue
            raise AssertionError("Unsafe legacy match")


def check(tmp):
    first = tmp / "travel"
    first.mkdir(mode=0o700)
    os.environ.update(HOME=str(tmp), HERMES_HOME=str(first))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    mod = importlib.import_module("onto-memory")
    check_legacy()
    state, device = mod.state, mod.device
    assert device.profile_ok()
    with patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True):
        assert device.select_mode() == "local"
        os.environ["SSH_CONNECTION"] = "test"
        assert device.select_mode() == "device"
    assert device.client_for("local") == "hermes-onto-memory-pkce"
    assert device.client_for("device") == "hermes-onto-memory"
    assert not device.attended()
    assert device.device_supported() == (sys.argv[1] == "device")
    user = str(uuid4())
    issued = []

    def request(slot, method, url, **kwargs):
        if method == "GET":
            data = {"sub": user}
        else:
            issued.append(url)
            data = dict(kwargs["json"], apiKey=uuid4().hex)
        return SimpleNamespace(status=200, body=json.dumps(data).encode())

    keys = {}
    with (patch.object(mod, "get_secret", keys.get),
          patch.object(mod, "save_env_value", keys.__setitem__),
          patch.object(mod, "credentialed_provider_request", request)):
        with state.exclusive():
            one = state.new_installation()
            assert mod.issue(one) == "saved"
            assert mod.issue(one) == "pending"
        original = state.read()
        assert original.phase == "saved" and len(issued) == 1
        provider = mod.OntoMemory()
        assert {item["name"] for item in provider.get_tool_schemas()} == {"onto_recall", "onto_remember"}
        with (patch.object(provider, "_verify", return_value="connected"),
              patch.object(mod, "save_config"),
              patch.object(device, "sign_in") as signin):
            assert provider._setup({"memory": {}}) == "connected"
            signin.assert_not_called()
        with patch.object(mod.deployment, "ISSUER", "https://example.invalid"):
            assert provider._local_status() == "deployment"
        clone = tmp / "clone"
        shutil.copytree(first, clone)
        os.environ["HERMES_HOME"] = str(clone)
        assert provider._local_status() == "deployment"
        second = tmp / "office"
        second.mkdir()
        os.environ["HERMES_HOME"] = str(second)
        assert provider._local_status() == "invalid"
        keys.clear()
        assert provider._local_status() == "new"
        with state.exclusive():
            two = state.new_installation()
            assert mod.issue(two) == "saved"
        other = state.read()
        assert other.owner == original.owner and other.installation != original.installation
        assert len(issued) == 2 and other.key_tag != original.key_tag
        os.environ["HERMES_HOME"] = str(first)
        assert provider._local_status() == "foreign"
        os.environ["HERMES_HOME"] = str(second)
        state.write(replace(other, expiry=1))
        assert provider._local_status() == "expired"
        assert len(issued) == 2
        link = tmp / "link"
        link.mkdir()
        (link / "onto-memory").symlink_to(first / "onto-memory")
        os.environ["HERMES_HOME"] = str(link)
        assert not device.profile_ok()
    print("PASS", sys.argv[1])


if __name__ == "__main__":
    assert __debug__
    with tempfile.TemporaryDirectory() as tmp, patch.object(socket.socket, "connect", side_effect=AssertionError):
        check(Path(tmp))
