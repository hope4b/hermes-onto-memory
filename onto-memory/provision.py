"""Account discovery over Onto. No cross-profile reads or implicit choice of a destination."""
from dataclasses import dataclass, replace
from hashlib import sha256
from uuid import UUID, uuid4

from . import attention, state
from .journal import Journal, core, current, identifier, require, require_private
from .personal import Destination

SPACE = "Hermes · Personal memory"
JOURNAL = "Hermes · Personal notes"
PREFIX = "Hermes private memory / "
# rc.4 used unrelated random UUIDs for the space marker and unclassified journal.
# Two rows suffice to reject an ambiguous marker, even if both UUIDs match.
LEGACY_QUERY = """query HermesJournal($realm: String!, $marker: String!) {
  entity(filter: {realm: {uuid: $realm}, comment: $marker}, first: 2) {
    uuid comment realm { uuid }
  }
}"""


@dataclass(frozen=True)
class Candidate:
    realm: str
    journal: str
    version: int
    marker: str
    space_name: str
    journal_name: str

    def binding(self, record):
        return dict(scope=attention.namespace(record), version=self.version, marker=self.marker,
                    realm=self.realm, journal=self.journal, submitted=True)


def reserve(record, plan):
    require(state.read() == record)
    return state.write(replace(record, provisioning=plan, memory_seen=True))


def remember_presence(record):
    if record.memory_seen:
        return record
    require(state.read() == record)
    return state.write(replace(record, memory_seen=True))


def marker_for(record, plan):
    if plan.get("version", 1) == 1:
        return PREFIX + plan["marker"]
    pair = f'v2 / {plan["marker"]} / {plan["journal"]}'
    # Correlation only. The marker is public metadata. Access is always checked
    # against live identity, membership, invitations and the journal itself.
    tag = sha256(f"{record.issuer}\n{record.core}\n{record.owner}\n{pair}".encode()).hexdigest()
    return PREFIX + pair + " / " + tag


def parse_marker(record, text):
    require(text.startswith(PREFIX))
    fields = text[len(PREFIX):].split(" / ")
    if len(fields) == 1:
        version, marker, journal = 1, fields[0], ""
    else:
        require(len(fields) == 4 and fields[0] == "v2")
        version, marker, journal = 2, fields[1], identifier(fields[2])
        require(UUID(journal).version == 4)
    require(UUID(identifier(marker)).version == 4)
    require(text == marker_for(record, dict(version=version, marker=marker, journal=journal)))
    return version, marker, journal


def inventory(record):
    """Detect disagreement before interpreting an empty result as permission to create."""
    user = current(record)
    roles = user["userRealmsRoles"]
    marked = {}
    all_ids = set()
    for row in roles:
        rid = identifier(row["realmId"])
        require(rid not in all_ids and isinstance(row["roleName"], str) and row["roleName"])
        all_ids.add(rid)
        comment = row["realmComment"]
        require(comment is None or isinstance(comment, str))
        if comment and comment.strip().casefold().startswith("hermes private memory"):
            record = remember_presence(record)
            require(row["roleName"] == "OWNER")
            parse_marker(record, comment)
            marked[rid] = comment
    record, zone = attention.current(record)
    require(not record.denied and set(zone.spaces) == all_ids)
    require(len(set(marked.values())) == len(marked))
    return record, user, zone, marked


def legacy_id(record, realm, marker):
    reply = core(record, "/graphql", {"query": LEGACY_QUERY,
                                      "variables": {"realm": realm, "marker": marker}})
    require(isinstance(reply, dict) and "errors" not in reply and isinstance(reply.get("data"), dict))
    rows = reply["data"].get("entity")
    require(isinstance(rows, list) and len(rows) == 1)
    row = rows[0]
    require(isinstance(row, dict) and row.get("comment") == marker and isinstance(row.get("realm"), dict))
    require(identifier(row["realm"].get("uuid")) == realm)
    return identifier(row.get("uuid"))


def entity(record, realm, journal, text):
    item = core(record, f"/realm/{identifier(realm)}/entity/{identifier(journal)}", realm=realm)["result"]
    require(item["uuid"] == journal and item["comment"] == text and isinstance(item["name"], str))
    return item


def guard_binding(record, realm, user, journal=None):
    plan = record.provisioning
    require(plan["scope"] == attention.namespace(record) and plan["submitted"] and plan["realm"] == realm)
    require(journal is None or plan["journal"] == journal)
    text = marker_for(record, plan)
    require([r["realmComment"] for r in user["userRealmsRoles"] if r["realmId"] == realm] == [text])
    entity(record, realm, plan["journal"], text)


def candidates(record, zone, marked):
    results = []
    for realm, text in marked.items():
        version, marker, journal = parse_marker(record, text)
        require_private(record, realm)
        if version == 1:
            journal = legacy_id(record, realm, text)
        item = entity(record, realm, journal, text)
        results.append(Candidate(realm, journal, version, marker, zone.spaces[realm].name, item["name"]))
    require(len({c.journal for c in results}) == len(results))
    return sorted(results, key=lambda c: (c.space_name.casefold(), c.journal_name.casefold(), c.realm))


def label(value):
    return " ".join("".join(c if c.isprintable() else " " for c in value).split())[:100] or "(unnamed)"


def consent(options, *, resume=False):
    """Return a choice, True for first creation, or None to cancel. No writes here."""
    chosen = True
    if options:
        print("Personal memory found in this Onto account. Space and journal:")
        for number, item in enumerate(options, 1):
            print(f"{number}. {label(item.space_name)} / {label(item.journal_name)} ({item.realm[:8]})")
        if len(options) > 1:
            number = input("Choose memory number [Enter cancels] ").strip()
            if not number.isascii() or not number.isdecimal() or len(number) > 6 or not 1 <= int(number) <= len(options):
                return None
            chosen = options[int(number) - 1]
        else:
            chosen = options[0]
        prompt = "Connect this private memory? [y/N] "
    else:
        if resume:
            print("Resume the reserved private journal in the existing space.")
        else:
            print("Create one dedicated personal space and journal for your Onto account.")
        prompt = "Enable private memory? [y/N] "
    print("Your connected Hermes installations will share this memory. Do not invite other people.")
    print("Allow automatic saving of personal facts, even without a separate request,")
    print("and sending retrieved memories and a snapshot to your model.")
    return chosen if input(prompt).strip().lower() in ("y", "yes") else None


def finish(record, plan):
    realm, journal = plan["realm"], plan["journal"]
    text = marker_for(record, plan)
    user = require_private(record, realm)
    guard_binding(record, realm, user, journal)
    Journal(record, realm).page(journal, 0, 1)
    record, _, _, marked = inventory(record)
    require(marked.get(realm) == text)
    require_private(record, realm)
    return record, Destination(realm, journal)


def complete_local(record, plan, realm):
    """Only the original reservation can authorize a journal POST."""
    require(plan["scope"] == attention.namespace(record))
    text = marker_for(record, plan)
    if not plan["realm"]:
        plan = dict(plan, realm=realm)
        record = reserve(record, plan)
    require(realm == plan["realm"])
    if not plan["submitted"]:
        require_private(record, realm)
        prefix = "/realm/" + realm + "/entity"
        require(core(record, prefix + "/" + plan["journal"], optional=True, realm=realm) is None)
        record, _, _, marked = inventory(record)
        require(marked == {realm: text})
        require_private(record, realm)
        plan = dict(plan, submitted=True)
        record = reserve(record, plan)
        result = core(record, prefix, {"id": plan["journal"], "name": JOURNAL, "comment": text}, realm=realm)
        require(result["status"] == "OK")
    return finish(record, plan)


def prepare(record):
    """Caller holds the installation lock throughout interactive setup."""
    record, user, zone, marked = inventory(record)
    plan = record.provisioning
    if plan:
        # An interrupted attempt or a disconnected known destination. Never
        # substitute a different account memory if this exact pair is missing.
        require(plan["scope"] == attention.namespace(record))
        text = marker_for(record, plan)
        matches = [rid for rid, value in marked.items() if value == text]
        require(len(matches) == 1 and plan["realm"] in ("", matches[0]))
        realm = matches[0]
        require_private(record, realm)
        if plan["submitted"]:
            item = entity(record, realm, plan["journal"], text)
            option = Candidate(realm, plan["journal"], plan.get("version", 1), plan["marker"],
                               zone.spaces[realm].name, item["name"])
            if not consent([option]):
                return None
        else:
            if not consent([], resume=True):
                return None
        record, _, _, latest = inventory(record)
        require(marked == latest)
        return complete_local(record, plan, realm)

    if marked:
        options = candidates(record, zone, marked)
        chosen = consent(options)
        if not chosen:
            return None
        record, _, zone, latest = inventory(record)
        require(marked == latest and candidates(record, zone, latest) == options)
        plan = chosen.binding(record)
        record = reserve(record, plan)
        return finish(record, plan)

    require(not record.memory_seen)
    if not consent([]):
        return None
    record, user, _, latest = inventory(record)
    require(not latest and not record.memory_seen and not record.provisioning)
    plan = dict(scope=attention.namespace(record), marker=str(uuid4()), realm="", journal=str(uuid4()),
                version=2, submitted=False)
    text = marker_for(record, plan)
    record = reserve(record, plan)
    result = core(record, "/realm", {"name": SPACE, "comment": text})
    realm = identifier(result["id"])
    members = result["users"]
    require(result["comment"] == text and result["name"] == SPACE and len(members) == 1
            and members[0]["userId"] == user["id"] and members[0]["realmId"] == realm
            and members[0]["roleName"] == "OWNER")
    record = reserve(record, dict(plan, realm=realm))
    record, _, _, latest = inventory(record)
    # A second device may have passed its own absence check at the same time.
    # No local lock can make two HTTP requests atomic across independent hosts.
    require(latest == {realm: text})
    return complete_local(record, record.provisioning, realm)
