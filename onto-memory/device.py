"""Interactive, profile-bound client of the Hermes plugin OAuth CLI."""
import os
import re
import subprocess
import sys
from pathlib import Path
from threading import Timer

from gateway.session_context import get_session_env
from hermes_constants import get_hermes_home

from .deployment import CLIENT, CLIENT_ENV, LOCAL_CLIENT, ISSUER, NAME, NOTICE, OAUTH_ID, TITLE

TARGET = f"{NAME}:{OAUTH_ID}"


def profile_ok():
    home = Path(get_hermes_home())
    folder = home / NAME
    try:
        return (home.is_absolute() and home.resolve() != Path("/")
                and home.is_dir() and home.stat().st_uid == os.getuid()
                and not folder.is_symlink()
                and (not folder.exists() or (
                    folder.is_dir() and folder.stat().st_uid == os.getuid()
                    and not folder.stat().st_mode & 0o077
                    and not any((folder / name).is_symlink()
                                for name in ("connection.json", "connection.lock")))))
    except (OSError, RuntimeError):
        return False


def attended():
    if not all(stream and stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr)):
        return False
    # A TTY alone is insufficient. Restrict login to the explicit setup command
    # outside a bound chat/agent turn, including PTYs created by terminal tools.
    if sys.argv[-3:] != ["memory", "setup", NAME] or not profile_ok():
        return False
    lineage = ("HERMES_TURN_LINEAGE", "HERMES_DELEGATED_CHILD_CONTEXT", "HERMES_KANBAN_TASK")
    if any(name in os.environ for name in lineage) or get_session_env("HERMES_SESSION_KEY"):
        return False
    flags = ("HERMES_NONINTERACTIVE", "HERMES_GATEWAY_SESSION", "HERMES_CRON_SESSION", "HERMES_SINGLE_QUERY_SESSION",
             "HERMES_YOLO_MODE", "HERMES_AGENT_SESSION", "HERMES_SESSION_PLATFORM")
    return not any(get_session_env(flag).strip().lower() not in ("", "false", "0", "no", "off")
                   for flag in flags)


def child_environment():
    # Keep the active profile and unattended indicators. Credentials are loaded by Hermes itself.
    names = ("SSH_TTY", "SSH_CONNECTION", "SSH_CLIENT", "HERMES_NONINTERACTIVE", "HOME", "LANG", "LC_ALL", "PATH", "SSL_CERT_FILE", "HTTPS_PROXY", "NO_PROXY",
             "HERMES_GATEWAY_SESSION", "HERMES_CRON_SESSION", "HERMES_SINGLE_QUERY_SESSION",
             "HERMES_YOLO_MODE", "HERMES_AGENT_SESSION", "HERMES_SESSION_PLATFORM",
             "HERMES_DISABLE_LAZY_INSTALLS")
    env = {name: os.environ[name] for name in names if name in os.environ}
    return dict(env, HERMES_HOME=str(get_hermes_home()), NO_COLOR="1")


def complete_link(link, code):
    return (bool(re.fullmatch(r"[A-Za-z0-9-]{1,80}", code))
            and link == ISSUER + "/device?user_code=" + code)


def auth_command():
    return [sys.executable, "-IBu", "-m", "hermes_cli.main", "auth", "add"]


def select_mode():
    remote = any(os.environ.get(name) for name in ("SSH_TTY", "SSH_CONNECTION", "SSH_CLIENT"))
    local = not remote and bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return "local" if local else "device"


def client_for(mode):
    return {"local": LOCAL_CLIENT, "device": CLIENT}[mode]


def device_supported():
    try:
        help_text = subprocess.run(auth_command() + ["--help"], env=child_environment(),
                                   stdin=subprocess.DEVNULL, capture_output=True, timeout=25, check=True)
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(re.search(rb"(?m)^\s*--device(?:\s|,|$)", help_text.stdout))


def sign_in(mode):
    if not attended() or mode != select_mode():
        return "unattended"
    local = mode == "local"
    args = auth_command() + [TARGET, "--device" if mode == "device" else "--no-browser"]
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, env=child_environment(),
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        timer = Timer(660 if local else 1850, proc.kill)  # Limit the child even if the host stops polling.
        timer.start()
        shown = False
        try:
            link, result, signed = "", "failed", False
            for line in proc.stdout:
                line = line.decode("utf-8", errors="replace").strip()
                if mode == "local" and line.startswith(ISSUER + "/protocol/openid-connect/auth?"):
                    if shown:
                        return "failed"
                    shown = True
                    print(f"\033[?1049h\033[2J\033[H{TITLE}\n{NOTICE}\n"
                          f"Same computer only. Open in a local browser:\n{line}\n"
                          "Press Ctrl+C to cancel.", flush=True)
                elif mode == "device" and line.startswith("1. Open: "):
                    link = line.removeprefix("1. Open: ")
                elif mode == "device" and line.startswith("2. If prompted, enter code: "):
                    code = line.removeprefix("2. If prompted, enter code: ")
                    if shown or not complete_link(link, code):
                        return "incomplete"
                    shown = True
                    print(f"\033[?1049h\033[2J\033[H{TITLE}\n{NOTICE}\n"
                          f"{link}\nCompare the code on your device if shown: {code}\n"
                          "Press Ctrl+C to cancel.", flush=True)
                elif "unrecognized arguments: --device" in line:
                    result = "unsupported"
                elif "sign-in was refused" in line or "sign-in was canceled" in line:
                    result = "denied"
                elif "sign-in code expired" in line:
                    result = "timed-out"
                elif "Login cancelled" in line:
                    result = "cancelled"
                elif line.startswith(f"Signed in to {OAUTH_ID} for plugin '{NAME}'"):
                    signed = True
            rc = proc.wait()
            if rc == 0 and shown and signed:
                return "approved"
            return "cancelled" if rc in (130, -2) else result
        except KeyboardInterrupt:
            return "cancelled"
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if shown:
                print("\033[2J\033[?1049l", end="", flush=True)


def sign_out():
    try:
        result = subprocess.run(
            [sys.executable, "-IBu", "-m", "hermes_cli.main", "auth", "logout", TARGET],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=child_environment(), timeout=45)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
