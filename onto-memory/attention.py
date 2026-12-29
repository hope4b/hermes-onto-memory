"""One list per installation/account in the active Hermes profile. No chat history."""
import hashlib
import json
import os
from dataclasses import dataclass, replace
from uuid import UUID

from agent.secret_scope import get_secret
from hermes_cli.config import load_config, save_config
from hermes_constants import get_hermes_home

from . import space_catalog, state
from .deployment import KEY_ENV, MCP_URL, NAME

HELP = ("Зона внимания Онто — показать, выбрать, добавить, исключить, очистить.\n"
        "Укажите точное название или UUID. Несколько пространств разделяйте запятой.\n"
        "Для уточнения используйте «название | часть описания» или UUID.")
VERBS = {"показать": "show", "выбрать": "select", "добавить": "add", "исключить": "remove",
         "очистить": "clear", "show": "show", "select": "select", "add": "add",
         "remove": "remove", "clear": "clear"}


@dataclass(frozen=True)
class Zone:
    spaces: dict[str, space_catalog.Space]
    selected: frozenset[str]

    @property
    def active(self):
        return self.selected.intersection(self.spaces)


class SelectionError(Exception):
    """Only operator-safe messages are raised here."""


def namespace(record):
    # A copied config must not opt in a different profile, installation or account.
    identity = [str(get_hermes_home().resolve()), record.issuer, record.core, MCP_URL,
                record.installation, record.owner]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def selection(record, settings):
    values = settings.get("attention", {}).get(namespace(record), [])
    if (not isinstance(values, list) or any(not isinstance(v, str) or str(UUID(v)) != v for v in values)
            or len(set(values)) != len(values)):
        raise ValueError("Invalid attention settings")
    return frozenset(values)


def read_settings(record):
    config = load_config()
    memory = config.get("memory", {})
    if memory.get("provider") != NAME or NAME in config.get("plugins", {}).get("disabled", []):
        raise SelectionError("Провайдер Онто отключён в этом профиле.")
    return selection(record, memory.get(NAME, {}))


def visible(record, key, directory=None):
    """Caller owns the profile lock. Keep an explicit 403 until MCP sees the loss."""
    spaces = space_catalog.fetch(key) if directory is None else directory.fetch(key)
    if record != state.read() or key != get_secret(KEY_ENV):
        raise SelectionError("Подключение изменилось. Проверьте профиль.")
    if record.denied:
        markers = set(record.denied)
        still_listed = []
        for rid in list(spaces):
            marker = record.denial(rid)
            if marker in markers:
                still_listed.append(marker)
                del spaces[rid]
        remaining = tuple(sorted(still_listed))
        if remaining != record.denied:
            record = state.write(replace(record, denied=remaining))
    return record, spaces


def current(record, directory=None):
    """Call under the installation lock. Never reuse a cached catalog or a different key."""
    if record is None or record.phase != "connected":
        raise SelectionError("Нет действующего подключения Онто. Проверьте hermes memory status.")
    key = get_secret(KEY_ENV)
    if not key or state.key_tag(record, key) != record.key_tag:
        raise SelectionError("Проверьте подключение Онто в текущем профиле.")
    read_settings(record)  # refuse inactive profiles before issuing any request
    record, spaces = visible(record, key, directory)
    return record, Zone(spaces, read_settings(record))


def _display(space):
    label = (space.name or "Без названия") + (f" — {space.description}" if space.description else "")
    # Untrusted MCP labels are display data, never commands, links or ANSI/Rich markup.
    label = "".join(c if c.isprintable() else " " for c in label)
    label = label.replace("[", "［").replace("]", "］")
    return f"{label}  ({space.id})"


def render(zone):
    active = zone.active
    lines = [f"Зона внимания Онто. Выбрано {len(zone.selected)}, активно {len(active)}."]
    for space in sorted(zone.spaces.values(), key=lambda s: (s.name.casefold(), s.id)):
        lines.append(("✓ " if space.id in active else "· ") + _display(space))
    for rid in sorted(zone.selected.difference(zone.spaces)):
        lines.append(f"– Нет доступа, выбор сохранён ({rid})")
    if not zone.spaces:
        lines.append("Нет доступных пространств.")
    return "\n".join(lines)


def _resolve(zone, target, removing):
    try:
        rid = str(UUID(target))
    except ValueError:
        pass
    else:
        if rid in zone.spaces or (removing and rid in zone.selected):
            return rid
        raise SelectionError("UUID недоступен. Выбор не изменён.")
    name, sep, hint = (part.strip().casefold() for part in target.partition("|"))
    if sep and any(s.name.casefold() == target.casefold() for s in zone.spaces.values()):
        raise SelectionError("Уточните пространство по UUID. Название содержит разделитель.")
    if not name or (sep and not hint):
        raise SelectionError(HELP)
    matches = [space for space in zone.spaces.values() if space.name.strip().casefold() == name
               and (not hint or hint in space.description.casefold())]
    if not matches:
        raise SelectionError("Нет точного совпадения. Проверьте список и укажите UUID. Выбор не изменён.")
    if len(matches) != 1:
        by = "UUID или частью описания" if any(s.description for s in matches) else "UUID"
        raise SelectionError(f"Уточните пространство. Повторите команду с {by}.\n"
                             + "\n".join(_display(s) for s in matches))
    return matches[0].id


def _change(zone, action, targets):
    if action == "clear":
        return frozenset()
    ids = frozenset(_resolve(zone, t, action == "remove") for t in targets)
    if action == "select":
        return ids
    if action == "add":
        return zone.selected | ids
    if action == "remove":
        return zone.selected - ids
    raise SelectionError(HELP)


def execute(raw):
    """Both CLI settings and slash commands take this path, including the final readback."""
    parts = raw.strip().split(maxsplit=1)
    action = VERBS.get(parts[0].casefold()) if parts else "show"
    targets = [t.strip() for t in parts[1].split(",")] if len(parts) == 2 else []
    if (not action or "" in targets or bool(targets) != (action in {"select", "add", "remove"})
            or any(c in raw for c in "\r\n\0")):
        return HELP, 2
    try:
        with state.exclusive():
            record = state.read()
            record, zone = current(record)
            if len(targets) > 1:
                combined = parts[1].casefold()
                if any("," in s.name and s.name.casefold() in combined for s in zone.spaces.values()):
                    raise SelectionError("Уточните выбор по UUID. В названии есть запятая.")
            if action != "show":
                proposed = _change(zone, action, targets)
                if proposed != zone.selected:
                    if state.read() != record or read_settings(record) != zone.selected:
                        raise SelectionError("Настройки изменились. Проверьте список и повторите команду.")
                    patch = {"attention": {namespace(record): sorted(proposed)}}
                    save_config({"memory": {NAME: patch}}, merge_existing=True)
                    if read_settings(record) != proposed:
                        raise SelectionError("Не удалось подтвердить сохранение. Проверьте настройки.")
                    zone = Zone(zone.spaces, proposed)
            return render(zone), 0
    except SelectionError as exc:
        return str(exc), 2
    except space_catalog.CatalogError:
        return "Каталог MCP недоступен. Выбор сохранён, активная зона пуста до успешной проверки.", 1
    except BlockingIOError:
        return "Настройки Онто заняты. Повторите команду.", 1
    except Exception:
        return "Не удалось проверить настройки Онто. Проверьте профиль и состояние подключения.", 1


def automated():
    return any(os.environ.get(name) not in (None, "", "0", "false") for name in (
        "HERMES_TURN_LINEAGE", "HERMES_DELEGATED_CHILD_CONTEXT", "HERMES_KANBAN_TASK",
        "HERMES_CRON_SESSION", "HERMES_AGENT_SESSION", "HERMES_SINGLE_QUERY_SESSION"))


def slash(raw_args, *, platform=None, source=None):
    """Hermes dispatches explicit slash commands outside model turns. No message hook."""
    local = (platform in ("cli", "tui", "local") and source is None) or (
        platform == "local" and getattr(source, "chat_type", None) == "dm"
        and not getattr(source, "is_bot", True))
    if not local or automated():
        return "Команда доступна в личном локальном диалоге Hermes."
    return execute(raw_args)[0]
