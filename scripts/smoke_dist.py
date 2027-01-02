#!/usr/bin/env python3
"""Smoke-test the exact wheel and sdist without an editable/source import.

Run with the target Python interpreter, e.g.:
    python scripts/smoke_dist.py --dist-dir dist --expected-version 1.3.2
Only temporary local files, MCP read-only calls, and normal package installation
are used. No device discovery, controller connection, model download or gameplay.
"""
from __future__ import annotations

import argparse
import email.parser
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import venv
import zipfile
from datetime import datetime


class SmokeError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise SmokeError(message)


def metadata_version(path: Path) -> str:
    if path.name.endswith(".whl"):
        with zipfile.ZipFile(path) as archive:
            names = [n for n in archive.namelist() if n.endswith(".dist-info/METADATA")]
            require(len(names) == 1, f"Expected one wheel METADATA: {path}")
            data = archive.read(names[0])
        parts = path.name[:-4].split("-")
        require(len(parts) in (5, 6) and parts[0] == "maa_mcp", f"Invalid wheel filename: {path}")
        filename_version = parts[1]
    elif path.name.endswith(".tar.gz"):
        with tarfile.open(path, "r:gz") as archive:
            entries = [m for m in archive.getmembers() if m.isfile() and m.name.count("/") == 1 and m.name.endswith("/PKG-INFO")]
            require(len(entries) == 1, f"Expected one top-level sdist PKG-INFO: {path}")
            stream = archive.extractfile(entries[0])
            require(stream is not None, f"Missing sdist metadata: {path}")
            with stream:
                data = stream.read()
        require(path.name.startswith("maa_mcp-"), f"Invalid sdist filename: {path}")
        filename_version = path.name[len("maa_mcp-"):-len(".tar.gz")]
    else:
        raise SmokeError(f"Unsupported distribution: {path}")
    metadata = email.parser.BytesParser().parsebytes(data)
    require(metadata.get("Name", "").lower().replace("_", "-") == "maa-mcp", f"Unexpected distribution name: {path}")
    version = metadata.get("Version")
    require(version and version == filename_version, f"Filename and metadata version disagree: {path.name} / {version}")
    return version


def isolated_env(root: Path) -> dict[str, str]:
    env = os.environ.copy()
    for name in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "__PYVENV_LAUNCHER__"):
        env.pop(name, None)
    home = root / "home"
    home.mkdir()
    for name, path in {
        "HOME": home, "USERPROFILE": home, "APPDATA": home / "appdata", "LOCALAPPDATA": home / "localappdata",
        "XDG_DATA_HOME": home / "data", "XDG_CONFIG_HOME": home / "config", "XDG_CACHE_HOME": home / "cache",
    }.items():
        path.mkdir(exist_ok=True)
        env[name] = str(path)
    # Recent platformdirs uses Windows Known Folders independently of APPDATA.
    # Explicit overrides keep app writes isolated; the installed probe below
    # fails safely if an older resolver does not honor these settings.
    env.update(WIN_PD_OVERRIDE_LOCAL_APPDATA=str(home / "localappdata"),
               WIN_PD_OVERRIDE_APPDATA=str(home / "appdata"),
               PYTHONNOUSERSITE="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
               PIP_DISABLE_PIP_VERSION_CHECK="1")
    return env


class StdioSession:
    def __init__(self, executable: Path, cwd: Path, env: dict[str, str], timeout: float):
        self.timeout = timeout
        self.messages: queue.Queue = queue.Queue()
        self.sequence = 0
        self.stderr = tempfile.TemporaryFile()
        try:
            # The executable is a fixed console entrypoint in our own clean venv;
            # all subprocess calls use a direct argv, not shell evaluation.
            self.child = subprocess.Popen([str(executable)], shell=False, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                          stdout=subprocess.PIPE, stderr=self.stderr)
        except BaseException:
            self.stderr.close()
            raise
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for line in self.child.stdout:
                self.messages.put(line)
        finally:
            self.messages.put(None)

    def _send(self, message):
        self.child.stdin.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
        self.child.stdin.flush()

    def notify(self, method):
        self._send({"jsonrpc": "2.0", "method": method})

    def request(self, method, params=None):
        self.sequence += 1
        request = {"jsonrpc": "2.0", "id": self.sequence, "method": method}
        if params is not None:
            request["params"] = params
        self._send(request)
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                line = self.messages.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty as exc:
                raise SmokeError(f"MCP request timed out: {method}") from exc
            require(line is not None, f"MCP server exited while waiting for {method}")
            try:
                response = json.loads(line.decode("utf-8"))
            except (UnicodeError, ValueError) as exc:
                raise SmokeError(f"Non-JSON MCP stdout: {line[:300]!r}") from exc
            require(isinstance(response, dict) and response.get("jsonrpc") == "2.0", f"Invalid MCP response: {response!r}")
            if "id" not in response and "method" in response:
                continue  # notifications (e.g. logging)
            require(response.get("id") == self.sequence, f"Unexpected response ID for {method}: {response!r}")
            require("error" not in response and "result" in response, f"MCP {method} failed: {response!r}")
            return response["result"]

    def close(self, success):
        try:
            try:
                self.child.stdin.close()
            except BrokenPipeError:
                pass
            try:
                code = self.child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait(timeout=10)
                if success:
                    raise SmokeError("MCP server did not exit after stdin closed")
            else:
                if success:
                    require(code == 0, f"MCP server shutdown exit code: {code}")
            self.reader.join(timeout=2)
            if success:
                require(not self.reader.is_alive(), "MCP stdout reader did not finish")
                while not self.messages.empty():
                    line = self.messages.get_nowait()
                    if line is not None:
                        message = json.loads(line.decode("utf-8"))
                        require(message.get("jsonrpc") == "2.0" and "method" in message and "id" not in message,
                                f"Unexpected trailing MCP stdout: {line[:300]!r}")
        finally:
            if not success or self.child.returncode != 0:
                self.stderr.seek(0)
                print(self.stderr.read()[-8000:].decode("utf-8", errors="replace"), file=sys.stderr)
            self.child.stdout.close()
            self.stderr.close()

    def __enter__(self):
        return self

    def __exit__(self, kind, *_):
        self.close(kind is None)


def tool_result(result):
    require(not result.get("isError", False), f"MCP tool error: {result!r}")
    content = result.get("content")
    require(isinstance(content, list) and content, f"Empty MCP tool content: {result!r}")
    if "structuredContent" in result:
        value = result["structuredContent"]
        if isinstance(value, dict) and set(value) == {"result"}:
            return value["result"]
        return value
    require(len(content) == 1 and content[0].get("type") == "text", f"Unexpected content: {content!r}")
    raw = content[0]["text"]
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def check_schema(tools, name, required=(), optional=()):
    schema = tools[name]["inputSchema"]
    require(schema.get("type") == "object", f"Invalid inputSchema for {name}")
    props = schema.get("properties", {})
    require(set(required) <= set(schema.get("required", [])), f"Missing required parameters for {name}")
    require(set(required) | set(optional) <= set(props), f"Missing schema properties for {name}")
    require(not set(optional) & set(schema.get("required", [])), f"Optional parameters required for {name}")
    return props


def smoke_entry(executable, cwd, env, version, timeout, pipeline_server, data_dir):
    require(executable.is_file(), f"Missing installed console script: {executable}")
    with StdioSession(executable, cwd, env, timeout) as session:
        init = session.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "maa-mcp-dist-smoke", "version": "1"}})
        require(isinstance(init.get("protocolVersion"), str) and "tools" in init.get("capabilities", {}), f"Invalid initialize response: {init!r}")
        require(init.get("serverInfo", {}).get("name") == "MaaMCP" and init["serverInfo"].get("version") == version,
                f"Server identity/version mismatch: {init!r}")
        session.notify("notifications/initialized")
        tools = {}
        cursor = None
        seen = set()
        while True:
            listed = session.request("tools/list", {"cursor": cursor} if cursor else {})
            for tool in listed["tools"]:
                require(tool["name"] not in tools, f"Duplicate tool: {tool['name']}")
                tools[tool["name"]] = tool
            cursor = listed.get("nextCursor")
            if not cursor:
                break
            require(cursor not in seen, "Repeated tools/list cursor")
            seen.add(cursor)
        expected = {"get_current_datetime", "load_pipeline", "ocr", "screencap", "run_pipeline", "get_pipeline_protocol"}
        if pipeline_server:
            expected |= {"start_pipeline", "stop_pipeline", "get_new_messages", "get_pipeline_status"}
        require(expected <= set(tools), f"Missing tools: {sorted(expected - set(tools))}")
        check_schema(tools, "load_pipeline", required=("pipeline_path",))
        for name in ("ocr", "screencap"):
            props = check_schema(tools, name, required=("controller_id",), optional=("region", "include_metadata"))
            require(props["include_metadata"].get("type") == "boolean" and props["include_metadata"].get("default") is False,
                    f"Unexpected {name} include_metadata contract")
        check_schema(tools, "run_pipeline", required=("controller_id", "pipeline_path"), optional=("timeout_seconds", "pipeline_override"))
        fixture = data_dir / "pipelines" / "smoke.json"
        expected_pipeline = {"Smoke": {"recognition": "DirectHit", "action": "DoNothing"}}
        fixture.parent.mkdir(parents=True, exist_ok=True)
        fixture.write_text(json.dumps(expected_pipeline), encoding="utf-8")
        outside = cwd / "outside.json"
        outside.write_text(json.dumps(expected_pipeline), encoding="utf-8")
        before = fixture.read_bytes(), outside.read_bytes()
        for _ in range(2):
            loaded = tool_result(session.request("tools/call", {"name": "load_pipeline", "arguments": {"pipeline_path": str(fixture)}}))
            require(loaded == expected_pipeline, f"Unexpected load_pipeline result: {loaded!r}")
            denied = tool_result(session.request("tools/call", {"name": "load_pipeline", "arguments": {"pipeline_path": str(outside)}}))
            require(isinstance(denied, str) and "路径越界" in denied, f"Unexpected traversal result: {denied!r}")
            require((fixture.read_bytes(), outside.read_bytes()) == before, "Read-only tool changed fixture contents")
            result = tool_result(session.request("tools/call", {"name": "get_current_datetime", "arguments": {}}))
            datetime.strptime(result, "%Y-%m-%d %H:%M:%S")
            if pipeline_server:
                status = tool_result(session.request("tools/call", {"name": "get_pipeline_status", "arguments": {}}))
                require(status.get("is_running") is False and status.get("controller_id") is None and status.get("pending") == 0,
                        f"Unexpected initial pipeline state: {status!r}")
            else:
                protocol = tool_result(session.request("tools/call", {"name": "get_pipeline_protocol", "arguments": {}}))
                require(isinstance(protocol, str) and "DirectHit" in protocol and "OCR" in protocol, "Unexpected pipeline protocol")
    print(f"  {executable.name}: handshake, {len(tools)} tools, schemas, repeated read-only results and shutdown OK", flush=True)


def smoke_artifact(artifact, version, root, timeout):
    print(f"Smoke {artifact.name} ({version})", flush=True)
    cwd = root / "cwd"
    cwd.mkdir()
    env = isolated_env(root)
    # Reuse downloads between the two independent venvs, not their installed packages.
    env.setdefault("PIP_CACHE_DIR", str(root.parent / "pip-cache"))
    venv_dir = root / "venv"
    venv.EnvBuilder(with_pip=True).create(venv_dir)
    scripts = venv_dir / ("Scripts" if os.name == "nt" else "bin")
    python = scripts / ("python.exe" if os.name == "nt" else "python")
    subprocess.run([str(python), "-m", "pip", "install", str(artifact)], cwd=cwd, env=env, shell=False, check=True, timeout=600)
    subprocess.run([str(python), "-m", "pip", "check"], cwd=cwd, env=env, shell=False, check=True, timeout=120)
    # Verify the distribution and import resolve inside the clean venv, and that
    # platformdirs is redirecting all server writes to our disposable home.
    probe = '''import importlib.metadata as m, json, pathlib, sys
import maa_mcp
from maa_mcp.paths import get_data_dir
print(json.dumps({"version": m.version("maa-mcp"), "module_version": maa_mcp.__version__,
"module": str(pathlib.Path(maa_mcp.__file__).resolve()), "prefix": sys.prefix,
"data_dir": str(get_data_dir().resolve()), "scripts": {e.name: e.value for e in m.distribution("maa-mcp").entry_points if e.group == "console_scripts"}}))'''
    report = json.loads(subprocess.check_output([str(python), "-c", probe], cwd=cwd, env=env, shell=False, timeout=120))
    require(report["version"] == report["module_version"] == version, f"Installed version mismatch: {report!r}")
    require(Path(report["module"]).is_relative_to(venv_dir.resolve()), f"Source import leaked: {report!r}")
    require(Path(report["prefix"]).resolve() == venv_dir.resolve(), f"Unexpected Python environment: {report!r}")
    require(Path(report["data_dir"]).is_relative_to((root / "home").resolve()), f"Unsafe external data directory: {report!r}")
    for name, value in (("maa-mcp", "maa_mcp.__main__:main"), ("maa-mcp-server", "maa_mcp.pipeline_server:main")):
        require(report["scripts"].get(name) == value, f"Wrong console script metadata: {name}")
        executable = scripts / (name + (".exe" if os.name == "nt" else ""))
        smoke_entry(executable, cwd, env, version, timeout, name == "maa-mcp-server", Path(report["data_dir"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifacts", nargs="*", type=Path)
    parser.add_argument("--dist-dir", type=Path)
    parser.add_argument("--expected-version", help="Exact normalized PEP 440 release version")
    parser.add_argument("--timeout", type=float, default=60, help="MCP response timeout, seconds")
    args = parser.parse_args()
    if args.dist_dir:
        require(not args.artifacts, "Use either --dist-dir or explicit artifact paths")
        wheels = sorted(args.dist_dir.glob("*.whl"))
        sdists = sorted(args.dist_dir.glob("*.tar.gz"))
        require(len(wheels) == len(sdists) == 1, "Expected exactly one wheel and one sdist")
        artifacts = wheels + sdists
    else:
        artifacts = args.artifacts
    require(artifacts and args.timeout > 0, "Provide artifacts and a positive timeout")
    artifacts = [p.resolve(strict=True) for p in artifacts]
    require(len(set(artifacts)) == len(artifacts), "Duplicate artifact paths")
    versions = [metadata_version(p) for p in artifacts]
    require(len(set(versions)) == 1, f"Distribution versions disagree: {versions}")
    if args.expected_version is not None:
        require(versions[0] == args.expected_version, f"Expected {args.expected_version}, found {versions[0]}")
    # Avoid a checkout-relative TMPDIR (or source-package imports from cwd).
    with tempfile.TemporaryDirectory(prefix="maa-mcp-dist-smoke-") as temp:
        root = Path(temp).resolve()
        require(not root.is_relative_to(Path(__file__).resolve().parents[1]), "Temporary workspace must be outside source checkout")
        for i, artifact in enumerate(artifacts):
            artifact_root = root / str(i)
            artifact_root.mkdir()
            smoke_artifact(artifact, versions[i], artifact_root, args.timeout)
    print(f"PASS: {len(artifacts)} installed distribution(s), both MCP entry points each", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (SmokeError, subprocess.SubprocessError, OSError, ValueError) as exc:
        print(f"Artifact smoke failed: {exc}", file=sys.stderr)
        sys.exit(1)
