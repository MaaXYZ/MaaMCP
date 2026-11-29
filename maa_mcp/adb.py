import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Optional

from maa.controller import AdbController
from maa.define import MaaAdbInputMethodEnum, MaaAdbScreencapMethodEnum
from maa.toolkit import AdbDevice, Toolkit

from maa_mcp.core import (
    mcp,
    object_registry,
    controller_info_registry,
    ControllerInfo,
    ControllerType,
)


def _uses_local_adb_server() -> bool:
    socket = os.environ.get("ADB_SERVER_SOCKET")
    host = os.environ.get("ANDROID_ADB_SERVER_ADDRESS", "localhost")
    if socket:
        if not socket.startswith("tcp:"):
            return False
        host, _, port = socket[4:].rpartition(":")
        if not port.isdigit():
            return False
    return host in {"", "localhost", "127.0.0.1", "::1", "[::1]"}


def _find_running_mumu_devices() -> list[AdbDevice]:
    if sys.platform != "win32" or not _uses_local_adb_server():
        return []

    devices: dict[str, AdbDevice] = {}
    program_dirs = dict.fromkeys((os.environ.get("ProgramW6432"), os.environ.get("ProgramFiles")))
    for program_dir in program_dirs:
        if not program_dir:
            continue
        bin_dir = Path(program_dir) / "Netease" / "MuMu Player 12" / "nx_main"
        manager = bin_dir / "MuMuManager.exe"
        adb_path = bin_dir / "adb.exe"
        if not manager.is_file() or not adb_path.is_file():
            continue

        # The manager lists running instances before any ADB transport is connected.
        try:
            result = subprocess.run(
                [str(manager), "info", "--vmindex", "all"],
                capture_output=True,
                check=True,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            payload = json.loads(result.stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
        if not isinstance(payload, dict):
            continue

        instances = [payload] if "is_android_started" in payload else payload.values()
        for instance in instances:
            if not isinstance(instance, dict) or instance.get("is_android_started") is not True:
                continue
            host, port = instance.get("adb_host_ip"), instance.get("adb_port")
            if host != "127.0.0.1" or type(port) is not int or not 1 <= port <= 65535:
                continue
            address = f"{host}:{port}"
            if address not in devices:
                devices[address] = AdbDevice(
                    name=f"{address}-{adb_path.as_posix()}",
                    adb_path=adb_path,
                    address=address,
                    screencap_methods=MaaAdbScreencapMethodEnum.Default,
                    input_methods=MaaAdbInputMethodEnum.Default,
                    config={},
                )
    return list(devices.values())


@mcp.tool(
    name="find_adb_device_list",
    description="""
    扫描并枚举当前系统中所有可用的 ADB 设备。

    返回值类型：
    - 设备名称列表

    重要约束：
    当返回多个设备时，必须立即暂停执行流程，向用户展示设备列表并等待用户明确选择。
    严禁在未获得用户确认的情况下自动选择设备。
""",
)
def find_adb_device_list() -> list[str]:
    device_list = Toolkit.find_adb_devices() or _find_running_mumu_devices()
    for device in device_list:
        object_registry.register_by_name(device.name, device)

    return [device.name for device in device_list]


@mcp.tool(
    name="connect_adb_device",
    description="""
    建立与指定 ADB 设备的连接，创建控制器实例。

    参数：
    - device_name: 目标设备名称，需通过 find_adb_device_list() 获取
    - target_short_side: 控制器截图短边，默认 720；可设为其他正整数。
      传 None 使用原始尺寸。OCR、动作和 Pipeline 均使用该控制器的截图坐标，
      非 720 模式需要匹配的模板及 ROI。

    返回值：
    - 成功：返回控制器 ID（字符串），用于后续所有设备操作
    - 失败：返回 None

    说明：
    控制器 ID 将用于后续的点击、滑动、截图等操作，请妥善保存。
""",
)
def connect_adb_device(
    device_name: str, target_short_side: Optional[int] = 720
) -> Optional[str]:
    if target_short_side is not None and (
        type(target_short_side) is not int or target_short_side <= 0
    ):
        raise ValueError("target_short_side must be a positive integer or None")
    device = object_registry.get(device_name)
    if not device:
        return None

    adb_controller = AdbController(
        device.adb_path,
        device.address,
        device.screencap_methods,
        device.input_methods,
        device.config,
    )
    if target_short_side is None:
        configured = adb_controller.set_screenshot_use_raw_size(True)
    else:
        configured = adb_controller.set_screenshot_target_short_side(target_short_side)
    if not configured:
        return None

    if not adb_controller.post_connection().wait().succeeded:
        return None
    controller_id = object_registry.register(adb_controller)

    connection_params = {
        "adb_path": device.adb_path,
        "address": device.address,
        "screencap_methods": device.screencap_methods,
        "input_methods": device.input_methods,
        "config": device.config,
        "target_short_side": target_short_side,
    }

    controller_info_registry[controller_id] = ControllerInfo(
        controller_type=ControllerType.ADB, connection_params=connection_params
    )
    return controller_id
