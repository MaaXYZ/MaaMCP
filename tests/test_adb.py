import json
import subprocess
import sys
from contextlib import nullcontext
from pathlib import PureWindowsPath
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
    monkeypatch.setattr(adb, "_windows_program_dirs", lambda: [tmp_path])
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

    assert names == [registration.args[0] for registration in register.call_args_list]
    devices = [registration.args[1] for registration in register.call_args_list]
    assert [device.address for device in devices] == ["127.0.0.1:16384", "127.0.0.1:16448"]
    assert all(device.adb_path == mumu_install.with_name("adb.exe") for device in devices)
    assert run.call_args.args[0] == ["MuMuManager.exe", "info", "--vmindex", "all"]
    assert run.call_args.kwargs["executable"] == str(mumu_install)
    assert run.call_args.kwargs["shell"] is False
    assert run.call_args.kwargs["timeout"] == 5


@pytest.mark.unit
@pytest.mark.parametrize("failure", [
    b"not JSON",
    b"[]",
    subprocess.TimeoutExpired("MuMuManager", 5),
    subprocess.CalledProcessError(1, "MuMuManager"),
])
def test_unusable_manager_warns_and_leaves_discovery_empty(monkeypatch, mumu_install, failure):
    run = Mock(side_effect=failure) if isinstance(failure, Exception) else Mock(
        return_value=SimpleNamespace(stdout=failure)
    )
    monkeypatch.setattr(adb.Toolkit, "find_adb_devices", lambda: [])
    monkeypatch.setattr(adb.subprocess, "run", run)
    logger = Mock()
    monkeypatch.setattr(adb, "logger", logger)

    assert _discover() == []
    logger.warning.assert_called_once()


@pytest.mark.unit
def test_program_dirs_read_literal_local_paths_from_machine_registry(monkeypatch):
    winreg = SimpleNamespace(HKEY_LOCAL_MACHINE=1, KEY_QUERY_VALUE=2, KEY_WOW64_64KEY=4, REG_SZ=1)
    winreg.OpenKey = Mock(return_value=nullcontext("machine-key"))
    winreg.QueryValueEx = Mock(side_effect=[(r"C:\Program Files", winreg.REG_SZ), (r"relative\path", winreg.REG_SZ)])
    monkeypatch.setitem(sys.modules, "winreg", winreg)
    monkeypatch.setattr(adb, "Path", PureWindowsPath)

    assert adb._windows_program_dirs() == [PureWindowsPath(r"C:\Program Files")]
    winreg.OpenKey.assert_called_once_with(
        winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion",
        0, winreg.KEY_QUERY_VALUE | winreg.KEY_WOW64_64KEY,
    )


@pytest.mark.unit
def test_mumu_discovery_ignores_program_files_environment(monkeypatch, mumu_install):
    program_files = str(mumu_install.parents[3])
    monkeypatch.setenv("ProgramFiles", program_files)
    monkeypatch.setenv("ProgramW6432", program_files)
    monkeypatch.setattr(adb, "_windows_program_dirs", lambda: [])
    monkeypatch.setattr(adb.Toolkit, "find_adb_devices", lambda: [])
    run = Mock()
    monkeypatch.setattr(adb.subprocess, "run", run)

    assert _discover() == []
    run.assert_not_called()


@pytest.mark.unit
def test_remote_adb_server_does_not_query_local_mumu(monkeypatch, mumu_install):
    run = Mock(side_effect=AssertionError)
    monkeypatch.setenv("ADB_SERVER_SOCKET", "tcp:remote.example:5037")
    monkeypatch.setattr(adb.Toolkit, "find_adb_devices", lambda: [])
    monkeypatch.setattr(adb.subprocess, "run", run)

    assert _discover() == []
    run.assert_not_called()
