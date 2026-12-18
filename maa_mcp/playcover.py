"""Connect to a running iOS app via PlayCover's local PlayTools service."""

import os
import platform
from concurrent.futures import Future
from threading import Lock, Thread

from maa import controller as maa_controller

from maa_mcp.core import (
    ControllerInfo,
    ControllerType,
    register_controller,
    setup_controller,
    mcp,
    validate_target_short_side,
)


_CONNECT_TIMEOUT = 5.0
_pending: set[int] = set()
_lock = Lock()


def _connect(controller_class, address, bundle_id, target_short_side, port):
    # Native wait and controller destruction can both block. Keep ownership in
    # the worker until setup finishes, with at most one pending job per port.
    result = Future()

    def worker():
        try:
            controller = controller_class(address, bundle_id)
            # MaaFramework verifies the PlayTools handshake, protocol version
            # and screen size on this same socket before reporting success.
            if setup_controller(controller, target_short_side) and controller.connected:
                result.set_result(controller)
            else:
                result.set_result(None)
        except Exception as exc:
            result.set_exception(exc)
        finally:
            with _lock:
                _pending.remove(port)

    with _lock:
        if port in _pending:
            return None
        _pending.add(port)
        try:
            thread = Thread(target=worker, daemon=True)
            thread.start()
        except RuntimeError:
            _pending.remove(port)
            raise

    thread.join(_CONNECT_TIMEOUT)
    return None if thread.is_alive() else result.result()


@mcp.tool(
    name="connect_playcover",
    description="""
    通过本机 PlayTools 服务连接 macOS 上由 PlayCover 运行的 iOS 应用。
    先启动目标应用并开启 PlayTools 的 MAA 支持，无需扫描 ADB 设备或窗口。

    - bundle_id: 目标应用的 Bundle ID，用作控制器标识。实际连接目标由端口决定。
    - port: 目标应用在 127.0.0.1 上的 PlayTools 端口，默认 1717。仅允许服务器配置的端口。
    - target_short_side: 截图短边，默认 720，传 None 使用原始尺寸。

    成功返回 controller_id，连接失败、已有连接正在建立或等待超过 5 秒时返回 None。请先截图确认目标应用。
    支持截图、OCR、点击、双击和滑动。请用 swipe 滚动，不支持键盘和文本输入。
    """,
)
def connect_playcover(
    bundle_id: str, port: int = 1717, target_short_side: int | None = 720
) -> str | None:
    validate_target_short_side(target_short_side)
    if not bundle_id.strip() or "\x00" in bundle_id:
        raise ValueError("bundle_id must be a non-empty app identifier without NUL")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("port must be an integer between 1 and 65535")
    allowed = os.environ.get("MAA_MCP_PLAYCOVER_PORTS", "1717")
    if str(port) not in {item.strip() for item in allowed.split(",")}:
        raise ValueError("PlayTools port not allowed by MAA_MCP_PLAYCOVER_PORTS")
    if platform.system() != "Darwin":
        raise RuntimeError("PlayCover requires macOS")

    # Older maafw wheels can still serve ADB and Win32 clients.
    controller_class = getattr(maa_controller, "PlayCoverController", None)
    if controller_class is None:
        raise RuntimeError("Upgrade maafw to a version with PlayCoverController")

    address = f"127.0.0.1:{port}"
    controller = _connect(controller_class, address, bundle_id, target_short_side, port)
    if controller is None:
        return None
    info = ControllerInfo(
        controller_type=ControllerType.PLAYCOVER,
        connection_params={"address": address, "bundle_id": bundle_id},
    )
    return register_controller(controller, info, target_short_side)
