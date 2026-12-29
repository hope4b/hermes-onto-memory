"""Build a deterministic, source-only archive without credentials or development files."""
import ast
import hashlib
import io
from pathlib import Path
import re
import tarfile

ROOT = Path(__file__).resolve().parent
FILES = """README.md after-install.md plugin.yaml __init__.py attention.py cli.py
deployment.py device.py journal.py personal.py provision.py space_catalog.py state.py""".split()


def build():
    src = ROOT / "onto-memory"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:", format=tarfile.USTAR_FORMAT) as tar:
        for name in sorted(FILES):
            raw = (src / name).read_bytes()
            if name.endswith(".py"):
                ast.parse(raw, name)
            if (re.search(rb"(?i)preprod|internal\.|/home/|/var/tmp|\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", raw)
                    or any(host != b"https://app.ontonet.ru"
                           for host in re.findall(rb"https?://[^/\s'\"<>]+", raw))):
                raise ValueError(name)
            entry = tarfile.TarInfo("onto-memory/" + name)
            entry.size, entry.mode = len(raw), 0o644
            tar.addfile(entry, io.BytesIO(raw))
    output = ROOT / "dist" / "onto-memory-prod-0.5.0-rc.7.tar"
    output.parent.mkdir(exist_ok=True)
    payload = buf.getvalue()
    digest = hashlib.sha256(payload).hexdigest()
    if output.exists() and output.read_bytes() != payload:
        raise FileExistsError("Build in a clean directory or bump the release version")
    output.write_bytes(payload)
    output.with_suffix(".tar.sha256").write_text(f"{digest}  {output.name}\n")
    print(digest)


if __name__ == "__main__":
    build()
