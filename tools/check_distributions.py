"""Verify the exact files we intend to release. Run under Python 3.12+."""

import email
import hashlib
import re
import sys
import tarfile
import zipfile
from pathlib import Path

import tomllib


def check(directory, tag=None):
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = project["version"]
    if tag and (not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag) or tag != f"v{version}"):
        raise ValueError(f"Expected tag v{version}")
    stem = f"turbo_whisper-{version}"
    wheel = directory / f"{stem}-py3-none-any.whl"
    source = directory / f"{stem}.tar.gz"
    if set(directory.glob("*.whl")) | set(directory.glob("*.tar.gz")) != {wheel, source}:
        raise ValueError("Missing or unexpected distributions")
    package = Path("src/turbo_whisper")
    files = [*package.glob("*.py"), package / "test-phrase.wav"]
    with zipfile.ZipFile(wheel) as archive, tarfile.open(source, "r:gz") as tar:
        for path in files:
            payload = path.read_bytes()
            if archive.read(f"turbo_whisper/{path.name}") != payload:
                raise ValueError(f"Wheel mismatch for {path.name}")
            if tar.extractfile(f"{stem}/{path.as_posix()}").read() != payload:
                raise ValueError(f"Source mismatch for {path.name}")
            if path.suffix == ".py":
                compile(payload, str(path), "exec")
        for payload in (
            archive.read(f"{stem}.dist-info/METADATA"),
            tar.extractfile(f"{stem}/PKG-INFO").read(),
        ):
            meta = email.message_from_bytes(payload)
            if meta["Name"] != project["name"] or meta["Version"] != version:
                raise ValueError("Distribution metadata mismatch")
        scripts = archive.read(f"{stem}.dist-info/entry_points.txt").decode()
        if "turbo-whisper = turbo_whisper.main:main" not in scripts:
            raise ValueError("Missing desktop entry point")
    with (directory / "SHA256SUMS").open("w", encoding="ascii", newline="\n") as out:
        for path in [wheel, source]:
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            print(digest, path.name, sep="  ", file=out)
    print(f"Verified both distributions for {version}")


if __name__ == "__main__":
    check(Path("dist"), sys.argv[1] if len(sys.argv) > 1 else None)
