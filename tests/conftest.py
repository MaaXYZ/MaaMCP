"""Native synthetic test fixtures; no physical device or optional debug DLL."""
import hashlib
import os
from pathlib import Path
import zipfile

import numpy as np
import pytest

from maa_mcp.core import object_registry
from maa_mcp import resource as resource_module
from maa_mcp.paths import get_resource_dir
from tests.synthetic_controller import ImageController

OCR_SHA256 = "c98af2a094b75986dd73b1f362a30e9eaeeffa1cf28a8a9fea80e6ccc8538baf"
OCR_FILES = ("det.onnx", "keys.txt", "rec.onnx")


@pytest.fixture
def isolated_resource(monkeypatch, tmp_path):
    """Keep native pipeline resource and its global cache independent per test."""
    default = tmp_path / "default_resource"
    default.mkdir()
    key = resource_module._GLOBAL_RESOURCE_KEY
    previous = object_registry.get(key)
    object_registry.unregister(key)
    monkeypatch.setattr(resource_module, "_resource_paths", [])
    monkeypatch.setattr(resource_module, "_loaded_paths", [])
    monkeypatch.setattr(resource_module, "_default_loaded", False)
    monkeypatch.setattr(resource_module, "get_resource_dir", lambda: default)
    try:
        yield
    finally:
        object_registry.unregister(key)
        if previous is not None:
            object_registry.register_by_name(key, previous)


@pytest.fixture
def synthetic_controller(isolated_resource):
    """Native Resource -> Tasker pipeline using a black synthetic frame."""
    controller = ImageController(np.zeros((720, 1280, 3), dtype=np.uint8))
    assert controller.post_connection().wait().succeeded
    cid = object_registry.register(controller)
    try:
        yield cid
    finally:
        tasker = object_registry.get(f"_tasker_{cid}")
        if tasker is not None:
            tasker.post_stop().wait()
        object_registry.unregister(f"_tasker_{cid}")
        object_registry.unregister(cid)


@pytest.fixture
def ocr_model_resource(tmp_path):
    """Mandatory profile requires a provisioned and content-pinned official archive."""
    archive = os.environ.get("MAA_OCR_MODEL_ARCHIVE")
    if not archive:
        if os.environ.get("MAA_NATIVE_E2E") == "1":
            pytest.fail("MAA_NATIVE_E2E=1 requires MAA_OCR_MODEL_ARCHIVE")
        resource_dir = get_resource_dir()
        model_dir = resource_dir / "model" / "ocr"
        if not all((model_dir / name).is_file() for name in OCR_FILES):
            pytest.skip("Local OCR model is not installed; provision MAA_OCR_MODEL_ARCHIVE")
        return resource_dir

    archive_path = Path(archive)
    assert archive_path.is_file(), f"Missing OCR archive: {archive_path}"
    assert hashlib.sha256(archive_path.read_bytes()).hexdigest() == OCR_SHA256, "OCR archive SHA-256 mismatch"
    model_dir = tmp_path / "resource" / "model" / "ocr"
    model_dir.mkdir(parents=True)
    with zipfile.ZipFile(archive_path) as bundle:
        # Explicit names only; never extract arbitrary paths from the archive.
        for name in OCR_FILES:
            (model_dir / name).write_bytes(bundle.read(name))
    return model_dir.parent.parent
