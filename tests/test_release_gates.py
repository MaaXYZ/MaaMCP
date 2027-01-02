"""Release gate regressions: explicit routes, metadata, and byte identity."""
from pathlib import Path
import io
import tarfile
import zipfile

import pytest

from scripts.release_manifest import manifest_text, verify_metadata
from scripts.release_selection import is_prerelease, select


@pytest.mark.unit
@pytest.mark.parametrize("event,ref_type,ref_name,manual,version,expected", [
    ("push", "tag", "v1.4.0", "", "", ("pypi", "1.4.0", "")),
    ("push", "tag", "v1.4.0-beta.1", "", "", ("pypi", "1.4.0b1", "")),
    ("push", "tag", "v1.4.0.post1", "", "", ("pypi", "1.4.0.post1", "")),
    ("workflow_dispatch", "branch", "main", "validate", "", ("validate", "", "")),
    ("workflow_dispatch", "tag", "v1.4.0", "validate", "", ("validate", "1.4.0", "")),
    ("workflow_dispatch", "branch", "main", "testpypi", "1.4.0rc1",
     ("testpypi", "1.4.0rc1", "1.4.0rc1")),
])
def test_release_selection(event, ref_type, ref_name, manual, version, expected):
    assert select(event, ref_type, ref_name, manual, version) == expected


@pytest.mark.unit
@pytest.mark.parametrize("event,ref_type,ref_name,manual,version", [
    ("push", "branch", "main", "", ""),
    ("push", "tag", "v1.4.0+local", "", ""),
    ("workflow_dispatch", "branch", "main", "pypi", "1.4.0"),
    ("workflow_dispatch", "branch", "main", "testpypi", ""),
    ("workflow_dispatch", "branch", "main", "testpypi", "1.4.0"),
    ("workflow_dispatch", "branch", "main", "testpypi", "1.4.0rc1+local"),
    ("workflow_dispatch", "branch", "main", "validate", "1.4.0rc1"),
])
def test_release_selection_rejects_unsafe_routes(event, ref_type, ref_name, manual, version):
    with pytest.raises(ValueError):
        select(event, ref_type, ref_name, manual, version)


@pytest.mark.unit
@pytest.mark.parametrize("version,expected", [
    ("1.4.0", False), ("1.4.0.post1", False), ("1.4.0rc1", True),
    ("1.4.0.dev1", True), ("1.4.0b2", True), ("", False),
])
def test_release_classification(version, expected):
    assert is_prerelease(version) is expected


def _write_dist(root: Path, wheel_ver="1.4.0", sdist_ver="1.4.0", metadata_ver=None):
    dist = root / "dist"
    dist.mkdir()
    wheel = dist / f"maa_mcp-{wheel_ver}-py3-none-any.whl"
    sdist = dist / f"maa_mcp-{sdist_ver}.tar.gz"
    with zipfile.ZipFile(wheel, "w") as z:
        z.writestr(f"maa_mcp-{wheel_ver}.dist-info/METADATA",
                   f"Name: maa-mcp\nVersion: {metadata_ver or wheel_ver}\n")
    data = f"Name: maa-mcp\nVersion: {sdist_ver}\n".encode()
    with tarfile.open(sdist, "w:gz") as t:
        entry = tarfile.TarInfo(f"maa_mcp-{sdist_ver}/PKG-INFO")
        entry.size = len(data)
        t.addfile(entry, io.BytesIO(data))
    return wheel, sdist


@pytest.mark.unit
def test_manifest_exact_bytes_and_expected_version(tmp_path):
    wheel, _ = _write_dist(tmp_path)
    assert str(verify_metadata(tmp_path, "v1.4.0")) == "1.4.0"
    original = manifest_text(tmp_path)
    assert original.count("\n") == 2
    with pytest.raises(ValueError, match="expected"):
        verify_metadata(tmp_path, "1.3.1")
    with wheel.open("ab") as f:
        f.write(b"tamper")
    assert manifest_text(tmp_path) != original


@pytest.mark.unit
def test_manifest_metadata_disagrees(tmp_path):
    _write_dist(tmp_path, metadata_ver="1.3.1")
    with pytest.raises(ValueError, match="metadata disagree"):
        verify_metadata(tmp_path)


@pytest.mark.unit
def test_manifest_versions_disagree(tmp_path):
    _write_dist(tmp_path, sdist_ver="1.3.1")
    with pytest.raises(ValueError, match="versions do not match"):
        verify_metadata(tmp_path)


@pytest.mark.unit
def test_manifest_rejects_extra_dist(tmp_path):
    _write_dist(tmp_path)
    (tmp_path / "dist" / "unexpected.tar.gz").write_bytes(b"unexpected")
    with pytest.raises(ValueError, match="precisely"):
        verify_metadata(tmp_path)
