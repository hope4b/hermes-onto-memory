"""Local archive installer. Runs the Hermes plugin manager, never signs in."""
import argparse
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory


def install(archive, digest):
    if not all(stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr)):
        raise SystemExit("Use an interactive private terminal.")
    if not shutil.which("hermes") or not shutil.which("git"):
        raise SystemExit("Add the selected Hermes installation and Git to PATH first.")
    match = re.fullmatch(r"onto-memory-prod-[0-9a-z.-]+\.tar", archive.name)
    profile = os.environ.get("HERMES_HOME", "")
    if not (match and Path(profile).is_absolute()
            and Path(profile).resolve() != Path("/") and Path(profile).is_dir()):
        raise SystemExit("Set HERMES_HOME to the dedicated profile for this deployment.")
    if any(name.startswith("ONTO_") for name in os.environ):
        raise SystemExit("Use a clean terminal without exported Onto credentials.")
    if not digest:
        checksum = archive.with_suffix(".tar.sha256").read_text(encoding="ascii").strip().split()
        if len(checksum) != 2 or checksum[1] != archive.name:
            raise SystemExit("Incorrect checksum file.")
        digest = checksum[0]
    raw = archive.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise SystemExit("Archive digest mismatch.")
    with TemporaryDirectory(prefix="onto-install-") as temp:
        package = Path(temp) / "onto-memory"
        package.mkdir(mode=0o700)
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar:
            for entry in tar:
                base = Path(entry.name).name
                if not (entry.isfile() and entry.name == "onto-memory/" + base
                        and re.fullmatch(r"[a-zA-Z_-]+\.(?:md|py|yaml)", base)):
                    raise SystemExit("Unexpected archive member.")
                with (package / base).open("xb") as f:
                    f.write(tar.extractfile(entry).read())
        for args in (["init", "-q"], ["add", "-f", "."],
                     ["-c", "user.name=Local", "-c", "user.email=local@example.invalid",
                      "-c", "commit.gpgsign=false", "commit", "-qm", "Reviewed plugin archive"]):
            subprocess.run(["git", "-C", str(package), *args], check=True)
        subprocess.run(["hermes", "plugins", "install", package.as_uri(), "--enable"], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--sha256", help="Expected SHA-256 from an independent source")
    os.umask(0o077)
    args = parser.parse_args()
    install(args.archive, args.sha256)
