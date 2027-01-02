"""Opt-in Wlr controller for a dedicated, private headless compositor."""

import os
import socket
import stat
import struct
import sys
from pathlib import Path


def _runtime() -> Path:
    if sys.platform != "linux":
        raise RuntimeError("connect_linux requires Linux")
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", ""))
    if (
        not runtime.is_absolute()
        or not runtime.name.startswith("maalab.")
        or "WAYLAND_SOCKET" in os.environ
    ):
        raise RuntimeError("Expected private runtime without inherited WAYLAND_SOCKET")
    directory = runtime.lstat()
    if (
        not stat.S_ISDIR(directory.st_mode)
        or stat.S_IMODE(directory.st_mode) != 0o700
        or directory.st_uid != os.getuid()
        or runtime.resolve() != runtime
    ):
        raise RuntimeError("Unsafe Wayland runtime directory")
    return runtime


def _private_fd() -> int:
    _runtime()
    value = os.environ["MAALAB_FDS"]
    if (
        "WAYLAND_DISPLAY" in os.environ
        or "MAALAB_SOCKET" in os.environ
        or not value.isascii()
        or not value.isdecimal()
        or len(value) > 10
    ):
        raise RuntimeError("Expected one isolated MAALAB_FDS endpoint")
    fd = int(value)
    try:
        if fd < 3 or not stat.S_ISSOCK(os.fstat(fd).st_mode):
            raise RuntimeError("Invalid Wayland FD")
        with socket.socket(fileno=os.dup(fd)) as sock:
            if (
                sock.family != socket.AF_UNIX
                or sock.type != socket.SOCK_STREAM
                or sock.getsockname()
                or sock.getpeername()
            ):
                raise RuntimeError("Expected an anonymous Unix stream socketpair")
            cred = sock.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("iII")
            )
            if struct.unpack("iII", cred)[1] != os.getuid():
                raise RuntimeError("Unexpected Wayland peer uid")
    except (OSError, OverflowError) as exc:
        raise RuntimeError("Invalid Wayland FD") from exc
    return fd


def _new_controller(path: Path):
    # Older bindings must still be able to import both MCP entry points.
    try:
        from maa.controller import LinuxController
        from maa.define import MaaLinuxInputMethodEnum, MaaLinuxScreencapMethodEnum
    except ImportError as exc:
        raise RuntimeError("Upgrade maafw to a version with LinuxController") from exc
    return LinuxController(
        {
            "wlr_socket_path": str(path),
            "screencap_method": MaaLinuxScreencapMethodEnum.Wlr.value,
            "input_method": MaaLinuxInputMethodEnum.Wlr.value,
        }
    )


class Session:
    """One device and one submitter, isolated to a throwaway compositor."""

    def __init__(self):
        os.environ["XDG_DATA_HOME"] = str(_runtime() / "mcp-data")
        from maa_mcp import pipeline_tools
        from maa_mcp.core import object_registry, setup_controller
        from maa_mcp.paths import get_data_dir

        self.tools = pipeline_tools
        self.registry = object_registry
        self.path = get_data_dir() / "pipelines"
        fd = _private_fd()
        self.ctrl = _new_controller(Path("/dev/null/no-wayland"))
        os.environ.pop("MAALAB_FDS")
        os.environ["WAYLAND_SOCKET"] = str(fd)
        try:
            if not setup_controller(self.ctrl, None) or not self.ctrl.connected:
                raise RuntimeError("Wlr connection failed")
        finally:
            os.environ.pop("WAYLAND_SOCKET", None)
        self.cid = self.registry.register(self.ctrl)

    @property
    def tasker(self):
        return self.registry.get("_tasker_" + self.cid)

    def close(self):
        return self.tools.stop_pipeline(self.cid)

    def install(self, graph, bundle, name):
        import json

        path = self.path / (name + ".json")
        saved = self.tools.save_pipeline(json.dumps(graph), str(path), overwrite=False)
        if saved != str(path) or json.loads(path.read_text()) != graph:
            raise RuntimeError(saved)
        self.path_to_graph = str(path)
        self.bundle = str(bundle.resolve())
        self.entry = next(iter(graph))

    def run(self, timeout):
        # Timeout of the outgoing edge belongs to its source node.
        result = self.tools.run_pipeline(
            self.cid,
            self.path_to_graph,
            entry=self.entry,
            resource_path=self.bundle,
            start_agent=False,
            pipeline_override={"Open": {"timeout": timeout}},
            timeout_seconds=22,
        )
        if not isinstance(result, dict) or result.get("error"):
            raise RuntimeError(result)
        return result

    def stop_current(self, tasker, job, still_current):
        from maa_mcp.agent_supervisor import _stop_tasker, lifecycle_lock

        with lifecycle_lock(self.cid):
            if (
                job.done()
                or self.tasker is not tasker
                or not tasker.running
                or tasker.stopping
                or not still_current()
            ):
                return False
            if not _stop_tasker(self.cid, tasker, 3.0):
                raise TimeoutError("unconfirmed stop, no handoff")
            return True

    def sample(self):
        # Read-only during graph execution. Never post a second capture here.
        return self.ctrl.cached_image[:, :, ::-1].copy()

    def capture(self):
        if self.tasker and (self.tasker.running or self.tasker.stopping):
            raise RuntimeError("capture still owned by the graph")
        job = self.ctrl.post_screencap().wait()
        if not job.succeeded:
            raise RuntimeError("no fresh frame")
        return self.sample()

    def click(self, pos):
        if (
            self.tasker and (self.tasker.running or self.tasker.stopping)
        ) or not self.ctrl.connected:
            raise RuntimeError("device is not available for handoff")
        if not self.ctrl.post_click(*pos).wait().succeeded:
            raise RuntimeError("input unconfirmed, no retry")
