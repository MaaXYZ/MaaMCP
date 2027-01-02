"""Verify a build's two distributions and record their exact bytes.

No distribution is extracted or executed here. The matrix installs/tests these
same files in isolated environments before the publishing jobs consume them.
"""
from __future__ import annotations

import argparse
import hashlib
from email.parser import BytesParser
from pathlib import Path
import tarfile
import zipfile

from packaging.utils import canonicalize_name, parse_sdist_filename, parse_wheel_filename
from packaging.version import Version


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        h = hashlib.sha256()
        for data in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(data)
        return h.hexdigest()


def _metadata(path: Path) -> tuple[str, Version]:
    if path.suffix == ".whl":
        name, version, _, _ = parse_wheel_filename(path.name)
        with zipfile.ZipFile(path) as archive:
            matches = [entry for entry in archive.namelist()
                       if entry.endswith(".dist-info/METADATA") and entry.count("/") == 1]
            if len(matches) != 1:
                raise ValueError(f"{path.name}: expected exactly one wheel METADATA")
            metadata = BytesParser().parsebytes(archive.read(matches[0]))
    else:
        name, version = parse_sdist_filename(path.name)
        with tarfile.open(path, "r:gz") as archive:
            matches = [entry for entry in archive.getmembers()
                       if entry.isfile() and entry.name.endswith("/PKG-INFO")
                       and entry.name.count("/") == 1]
            if len(matches) != 1:
                raise ValueError(f"{path.name}: expected exactly one top-level PKG-INFO")
            stream = archive.extractfile(matches[0])
            if stream is None:
                raise ValueError(f"{path.name}: missing PKG-INFO")
            with stream:
                metadata = BytesParser().parsebytes(stream.read())
    if (canonicalize_name(metadata.get("Name", "")) != name
            or Version(metadata.get("Version", "")) != version):
        raise ValueError(f"{path.name}: filename and package metadata disagree")
    if name != "maa-mcp":
        raise ValueError(f"{path.name}: expected maa-mcp, got {name}")
    return name, version


def distributions(root: Path) -> list[Path]:
    items = sorted((root / "dist").iterdir())
    if (len(items) != 2 or not all(p.is_file() and not p.is_symlink() for p in items)
            or sum(p.name.endswith(".whl") for p in items) != 1
            or sum(p.name.endswith(".tar.gz") for p in items) != 1):
        raise ValueError("expected precisely one wheel and one sdist in artifact/dist")
    return items


def verify_metadata(root: Path, expected: str = "") -> Version:
    versions = {_metadata(p)[1] for p in distributions(root)}
    if len(versions) != 1:
        raise ValueError("wheel and sdist versions do not match")
    version = versions.pop()
    if expected and version != Version(expected):
        raise ValueError(f"expected {expected}, built {version}")
    return version


def manifest_text(root: Path) -> str:
    return "".join(f"{_digest(p)}  dist/{p.name}\n" for p in distributions(root))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("create", "verify"))
    parser.add_argument("root", type=Path)
    parser.add_argument("--expected-version", default="")
    args = parser.parse_args()
    version = verify_metadata(args.root, args.expected_version)
    path = args.root / "SHA256SUMS"
    expected_manifest = manifest_text(args.root)
    if args.action == "create":
        path.write_text(expected_manifest, encoding="utf-8", newline="\n")
    elif path.read_text(encoding="utf-8") != expected_manifest:
        raise ValueError("distribution SHA-256 manifest mismatch")
    print(version)


if __name__ == "__main__":
    main()
