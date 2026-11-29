import json
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from maa_mcp import adb


def _discover():
    tool = adb.find_adb_device_list
    return getattr(tool, "fn", tool)()


@pytest.fixture
def mumu_install(monkeypatch, tmp_path):
    monkeypatch.setattr(adb, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.delenv("ProgramW6432", raising=False)
    monkeypatch.delenv("ADB_SERVER_SOCKET", raising=False)
    monkeypatch.delenv("ANDROID_ADB_SERVER_ADDRESS", raising=False)
    bin_dir = tmp_path / "Netease" / "MuMu Player 12" / "nx_main"
    bin_dir.mkdir(parents=True)
    manager = bin_dir / "MuMuManager.exe"
    manager.touch()
    (bin_dir / "adb.exe").touch()
    return manager


@pytest.mark.unit
def test_native_discovery_takes_precedence(monkeypatch):
    device = SimpleNamespace(name="native")
    register = Mock()
    monkeypatch.setattr(adb.Toolkit, "find_adb_devices", lambda: [device])
    monkeypatch.setattr(adb, "_find_running_mumu_devices", Mock(side_effect=AssertionError))
    monkeypatch.setattr(adb.object_registry, "register_by_name", register)

    assert _discover() == ["native"]
    register.assert_called_once_with("native", device)


@pytest.mark.unit
def test_empty_discovery_registers_running_local_mumu(monkeypatch, mumu_install):
    running = {"is_android_started": True, "adb_host_ip": "127.0.0.1", "adb_port": 16384}
    payload = {
        "0": running,
        "1": {**running, "is_android_started": False, "adb_port": 16416},
        "2": {**running, "adb_host_ip": "192.0.2.1"},
        "3": {**running, "adb_port": True},
        "4": running,
        "5": {**running, "adb_port": 16448},
    }
    run = Mock(return_value=SimpleNamespace(stdout=json.dumps(payload).encode()))
    register = Mock()
    monkeypatch.setattr(adb.Toolkit, "find_adb_devices", lambda: [])
    monkeypatch.setattr(adb.subprocess, "run", run)
    monkeypatch.setattr(adb.object_registry, "register_by_name", register)

    names = _discover()

    assert names == [call.args[0] for call in register.call_args_list]
    devices = [call.args[1] for call in register.call_args_list]
    assert [device.address for device in devices] == ["127.0.0.1:16384", "127.0.0.1:16448"]
    assert all(device.adb_path == mumu_install.with_name("adb.exe") for device in devices)
    assert run.call_args.args[0] == [str(mumu_install), "info", "--vmindex", "all"]
    assert run.call_args.kwargs["timeout"] == 5


@pytest.mark.unit
@pytest.mark.parametrize("failure", [b"not JSON", subprocess.TimeoutExpired("MuMuManager", 5)])
def test_unusable_manager_leaves_discovery_empty(monkeypatch, mumu_install, failure):
    run = Mock(side_effect=failure) if isinstance(failure, Exception) else Mock(
        return_value=SimpleNamespace(stdout=failure)
    )
    monkeypatch.setattr(adb.Toolkit, "find_adb_devices", lambda: [])
    monkeypatch.setattr(adb.subprocess, "run", run)

    assert _discover() == []


@pytest.mark.unit
def test_remote_adb_server_does_not_query_local_mumu(monkeypatch, mumu_install):
    run = Mock(side_effect=AssertionError)
    monkeypatch.setenv("ADB_SERVER_SOCKET", "tcp:remote.example:5037")
    monkeypatch.setattr(adb.Toolkit, "find_adb_devices", lambda: [])
    monkeypatch.setattr(adb.subprocess, "run", run)

    assert _discover() == []
    run.assert_not_called()
