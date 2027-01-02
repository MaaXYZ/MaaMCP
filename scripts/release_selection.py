"""Resolve the exact workflow source and one publishing destination."""
from __future__ import annotations

import os
import subprocess
from packaging.version import Version


def select(event: str, ref_type: str, ref_name: str,
           manual_destination: str, test_version: str) -> tuple[str, str, str]:
    """Return (destination, expected_version, TestPyPI-only rehearsal version)."""
    if event == "push" and ref_type == "tag" and ref_name.startswith("v"):
        v = Version(ref_name)
        if v.local is not None:
            raise ValueError("PyPI does not accept local version identifiers")
        return "pypi", str(v), ""
    if event != "workflow_dispatch":
        raise ValueError("invalid publishing trigger")
    if manual_destination == "validate":
        if test_version:
            raise ValueError("test_version is only for TestPyPI")
        return "validate", str(Version(ref_name)) if ref_type == "tag" else "", ""
    if manual_destination == "testpypi":
        v = Version(test_version)
        if not v.is_prerelease or v.local is not None:
            raise ValueError("TestPyPI requires an explicit prerelease/dev version without local suffix")
        return "testpypi", str(v), str(v)
    raise ValueError("invalid manual destination")


def is_prerelease(version: str) -> bool:
    """PEP 440 post-releases are stable; alpha/beta/rc/dev are prereleases."""
    return Version(version).is_prerelease if version else False


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def main() -> None:
    e = os.environ
    destination, version, rehearsal = select(
        e["EVENT"], e["REF_TYPE"], e["REF_NAME"],
        e["MANUAL_DESTINATION"], e["TEST_VERSION"],
    )
    source = git("rev-parse", "HEAD")
    if source != git("rev-parse", e["SOURCE_SHA"] + "^{commit}"):
        raise SystemExit("checkout does not match event source")
    if destination == "pypi":
        if git("rev-parse", "refs/tags/" + e["REF_NAME"] + "^{commit}") != source:
            raise SystemExit("tag does not match event source")
        # Production tags must refer to code already on main.
        subprocess.run(["git", "merge-base", "--is-ancestor", source, "origin/main"], check=True)
    with open(e["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
        for key, value in (("source", source), ("version", version),
                           ("rehearsal", rehearsal), ("destination", destination),
                           ("prerelease", str(is_prerelease(version)).lower())):
            f.write(f"{key}={value}\n")


if __name__ == "__main__":
    main()
