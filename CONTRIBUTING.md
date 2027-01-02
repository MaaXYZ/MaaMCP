# Contributing to MaaMCP

This file documents MaaMCP's architecture, development commands, and contribution guidelines
for both human contributors and AI agents.

AI agents should also read [AGENTS.md](AGENTS.md) for agent-specific operating notes.

## Project Overview

MaaMCP is an MCP (Model Context Protocol) server that exposes MaaFramework's automation capabilities to AI assistants. It provides Android device control via ADB, Windows desktop automation via window handles and PlayCover control via PlayTools on macOS.

## Development Commands

```bash
# Install dependencies in development mode
pip install -e .

# Run MCP server (standard serial mode)
maa-mcp
# or
python -m maa_mcp

# Run MCP server (pipeline mode with background screenshot thread)
maa-mcp-server
# or
python -m maa_mcp.pipeline_server

# Run tests
pytest tests/ -v
pytest tests/test_basic.py -v  # run specific file
```

## Commit messages

- Conventional Commits SHOULD be used (e.g. `fix(jsonc): ...`, `feat(pipeline): ...`, `docs: ...`).
- AI agents SHOULD add `Co-authored-by: Model (thinking level) <noreply@vendor.com>` identifying the model and its thinking level.

## Architecture

### Entry Points

The package has multiple entry points defined in `pyproject.toml`:
- `maa-mcp` / `maa_mcp`: Standard MCP server ([__main__.py](maa_mcp/__main__.py))
- `maa-mcp-server` / `maa_mcp_server`: Pipeline server with multi-threaded background monitoring ([pipeline_server.py](maa_mcp/pipeline_server.py))

### Core Components

- __[core.py](maa_mcp/core.py)__: Creates the FastMCP server instance, global registries (`object_registry`, `controller_info_registry`), and `ControllerInfo` dataclass
- __[registry.py](maa_mcp/registry.py)__: `ObjectRegistry` class for managing controller instances by ID
- __[paths.py](maa_mcp/paths.py)__: Cross-platform data directory management using `platformdirs`

### Module Responsibilities

| Module | Purpose |
|--------|---------|
| `adb.py` | ADB device discovery (`find_adb_device_list`) and connection (`connect_adb_device`) |
| `playcover.py` | Local PlayTools connection (`connect_playcover`) on macOS |
| `win32.py` | Windows window discovery (`find_window_list`) and connection (`connect_window`) |
| `vision.py` | Screen capture (`screencap`) and OCR recognition (`ocr`) |
| `control.py` | Input operations: `click`, `double_click`, `swipe`, `input_text`, `click_key`, `keyboard_shortcut`, `scroll` |
| `resource.py` | Global `Resource`/`Tasker` cache; multi-bundle resource path loading; pipeline node management |
| `download.py` | OCR model file download utilities |
| `agent_supervisor.py` | __Agent 子进程生命周期管理__（MFAAvalonia 风格）：从 `interface.json` 读 agent 配置、TCP 模式启子进程、Windows JobObject 绑定、stdout/stderr 流式日志、`start` / `stop` / `shutdown_all` API（[设计文档](docs/research/custom-action-support.md)） |
| `pipeline_tools.py` | Pipeline protocol docs, single/multi-file `load_pipeline` & `run_pipeline`, `save_pipeline`, `clear_pipeline_resources`, __`stop_pipeline`__（原子地关 Tasker / Agent 子进程 / OCR 循环） |
| `pipeline/` | Pipeline mode state management and logging |

### Two Operation Modes

1. __Serial Mode__: Synchronous execution where each operation waits for the previous to complete
2. __Pipeline Mode__: Multi-threaded mode where a background thread continuously captures screenshots and caches them in a queue for the main thread to process decisions

### Controller Pattern

All device/window control flows through:
1. Discover devices/windows or supply the PlayCover app bundle ID and local PlayTools port directly
2. Connection functions create `AdbController`, `Win32Controller` or `PlayCoverController` instances (from `maafw`) and register them in `object_registry`
3. Operations use `controller_id` to look up the controller in `object_registry`
4. `controller_info_registry` stores metadata (controller type, connection params) for each `controller_id`

### Key Dependencies

- `maafw>=5.2.6`: Core automation framework (MaaFramework)
- `fastmcp>=2.0.0`: MCP server framework
- `opencv-python>=4.0.0`: Image processing for screenshots
- `loguru>=0.7.0`: Logging
- `platformdirs>=4.0.0`: Cross-platform paths

### Multi-File Pipeline Loading

`run_pipeline(controller_id, pipeline_path)` accepts either a single path (`str`) or a list of paths (`list[str]`). When multiple files are provided, nodes from all files are merged into the same global node table; node `next` references resolve in the merged namespace (cross-file references work).

Conflict handling:

- Default `on_conflict="strict"`: any node name conflict raises an error and writes nothing to the Resource
- `on_conflict="overwrite"`: later file's entire node replaces earlier file's (MaaFramework default); conflicts are reported in `result.warnings`

Loading is atomic: all pre-validation (file existence, JSON validity, conflict detection) must pass before a single `Resource.override_pipeline(merged)` call writes to the Resource. Failures leave the Resource unchanged.

Once loaded, pipeline nodes persist in the Resource until `clear_pipeline_resources()` is called or the process exits.

### JSONC Support (issue #38)

MaaFramework's own pipeline parser (meojson `json::parsec`) accepts JSONC, so MaaMCP must too — otherwise the same file loads in MaaFramework but fails in MaaMCP.

[jsonc.py](maa_mcp/jsonc.py) re-implements that semantics in Python (zero new dependencies):

- Allowed: `//` line comments, `/* */` block comments, trailing commas in objects/arrays (a comma in an *empty* container — `{,}` / `[,]` — is still a syntax error, same as MaaFramework)
- Rejected (same as MaaFramework): unquoted keys, single-quoted strings, `NaN` / `Infinity`, duplicate keys, lone surrogates (e.g. `"\ud800"`)

Where it applies: pipeline files read by `load_pipeline` / `run_pipeline` / `benchmark_node`, the `pipeline_json` string passed to `save_pipeline` (output is still normalized standard JSON — comments are dropped), and `interface.json` read by the agent supervisor.

Implementation note: comments are replaced with equal-length whitespace (newlines preserved), then trailing commas are stripped, then the text goes to stdlib `json.loads`. Byte offsets are preserved, so stdlib's line/column error positions apply directly to the original file (a leading UTF-8 BOM shifts them by one character, since the BOM is stripped before parsing).

Three deliberate deviations from meojson:

1. Numbers that overflow to `inf` (`1e999`) are rejected — MaaMCP re-serializes the parsed result into strict JSON for `Resource.override_pipeline`, so meojson's literal round-trip would write back the invalid literal `Infinity`.
2. `loads` accepts any top-level value while meojson only accepts objects/arrays (callers still require a non-empty object).
3. Trailing residue __after__ the top-level value is reported as an error. meojson's `skip_whitespace` conflates "end of input" with "malformed comment start", so it silently accepts and discards a trailing `/x` or an unterminated block comment; MaaFramework inherits that. This direction is __stricter__ — MaaMCP never accepts a file MaaFramework rejects. An unterminated comment __inside__ the document is rejected by both.

`interface.json` caveat: MaaMCP tolerates comments there, and so does MFAAvalonia (Newtonsoft.Json skips comments). But MAAGC's own `agent/main.py` reads that file with stdlib `json.load` to detect the version — a commented `interface.json` makes it log an exception and fall back to version `"unknown"` (it only decides dev-mode vs. venv setup). Keep `interface.json` comment-free if you rely on MAAGC's version detection.

### Agent Subprocess Lifecycle (Custom Action Support)

For pipelines containing `action: "Custom"` nodes (e.g. MAAGC's `TaskProcessor` / `YearlyTaskProcessor`), MaaMCP spawns a Python agent subprocess to host the custom callbacks, following the MFAAvalonia pattern.

__How it works__:

1. When `run_pipeline` is called with a `resource_path`, the supervisor ([agent_supervisor.py](maa_mcp/agent_supervisor.py)) looks up the chain for an `interface.json` containing an `agent` block.
2. If found, it generates a random 8-char identifier, creates an `AgentClient.create_tcp(0)` (OS-assigned port → identifier `"127.0.0.1:<port>"`), and binds it to the Resource + Controller + Tasker.
3. The agent Python subprocess is launched with the identifier appended as the last CLI argument (MAAGC `agent/main.py:382` reads it via `sys.argv[-1]`).
4. On Windows, the subprocess is bound to a `JobObject` with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` so a `taskkill /F` on MaaMCP automatically reaps the agent. On POSIX, `start_new_session=True` is used plus an `atexit` fallback.

__Lifecycle contract__:

- `run_pipeline` auto-starts the agent when `start_agent=True` (default).
- `stop_pipeline(controller_id)` atomically stops: OCR loop → `tasker.post_stop()` (bounded status polling) → `AgentClient.disconnect()` → subprocess `terminate()` (3s grace) → `kill()` → registry cleanup.
- If the native stop is not confirmed within 3 seconds, the controller, Tasker and Agent stay registered for a retry; the result has `tasker_stopped=false` and `registry_cleaned=false`. New pipeline submissions are rejected until stop finishes. A timed-out stop job is polled again on retry rather than reposted. If process exit cannot be confirmed, registry cleanup is also deferred.
- `atexit` registers `agent_supervisor.shutdown_all()` as a final safety net. Unlike a live stop, interpreter exit has no retry caller, so an unconfirmed teardown tries to terminate the tracked child without disconnecting the possibly active native Tasker.

__The agent config schema__ (read from `interface.json`):

```json
{
  "agent": {
    "child_exec": "python",
    "child_args": ["-u", "agent/main.py"],
    "identifier": "optional-fixed-id",
    "timeout": 30,
    "auto_start": true
  }
}
```

__Required MCP tool hygiene__: The AI must call `stop_pipeline(controller_id)` after running a pipeline that auto-started an agent. Otherwise the agent subprocess remains running in the background, holding the TCP port, CPU and memory. JobObject on Windows is a safety net but does not free MaaMCP-side resources (TCP socket, registry entries, loguru file handles).

See [docs/research/custom-action-support.md](docs/research/custom-action-support.md) for the full design rationale and reference to [MFAAvalonia's AgentHelper.cs](https://github.com/MaaXYZ/MFAAvalonia/blob/main/MFAAvalonia/Extensions/MaaFW/AgentHelper.cs).

## Data Storage

OCR models and screenshots are stored in platform-specific directories:

- Windows: `C:\Users\<user>\AppData\Local\MaaMCP\`
- macOS: `~/Library/Application Support/MaaMCP/`
- Linux: `~/.local/share/MaaMCP/`

## Testing

### Required pre-release validation

PR/main CI and production releases reuse `.github/workflows/validate-distributions.yml`. The workflow builds one wheel/sdist pair from the exact source commit, checks metadata/version and SHA-256, then runs the suite and isolated install smoke tests for both distributions across Windows/Linux/macOS × Python 3.10–3.13. Smoke tests launch the actual `maa-mcp` / `maa-mcp-server` CLIs, perform an MCP stdio handshake, verify tool contracts and harmless calls, and check clean process shutdown without touching a real device.

Run the mandatory native tests locally (requires permission for local Agent communication):

```bash
curl --fail --location --retry 3 https://download.maafw.xyz/MaaCommonAssets/OCR/ppocr_v5/ppocr_v5-zh_cn.zip -o /tmp/maamcp-ocr.zip
MAA_NATIVE_E2E=1 MAA_OCR_MODEL_ARCHIVE=/tmp/maamcp-ocr.zip pytest tests/ -v -rs
python -m build
python scripts/smoke_dist.py --dist-dir dist
```

The tests verify the pinned SHA-256 of the OCR archive; a missing or changed archive fails mandatory validation. This mode requires native Pipeline/Agent/OCR tests, not a real device; stress tests remain opt-in. Use the appropriate environment variable syntax and temporary directory on Windows.

Production PyPI publishing is triggered only by a pushed `v*` tag whose commit is on main, after the entire validation matrix passes against the same artifacts. GitHub Release creation follows successful PyPI publishing. A manual Actions run defaults to validation only (no publication or GitHub Release); explicitly choosing `testpypi` and a prerelease/dev version (e.g. `1.4.0rc1`) rehearses independently without publishing to production PyPI.


### Stress tests are opt-in — never auto-pick a window

`tests/test_performance_stress.py` drives __real__ devices/windows (clicks, swipes, typed text, key presses). It is skipped unless `MAA_STRESS=1` is set, and the target must be named explicitly via `MAA_STRESS_DEVICE` / `MAA_STRESS_WINDOW`.

Do not "fix" it by picking `find_window_list()[0]`: the first desktop window is usually the user's editor (VS Code), and the stress test's synthetic clicks/keystrokes land on it — this closed VS Code during a plain `pytest tests/` run. This mirrors the rule in [win32.py](maa_mcp/win32.py): never auto-select a window when several are available.

## Localization

- [CONTRIBUTING.zh.md](CONTRIBUTING.zh.md): Chinese version of this document
- [AGENTS.md](AGENTS.md) / [AGENTS.zh.md](AGENTS.zh.md): agent guidance (English / Chinese)

__Rule__: When updating this file, always sync changes to CONTRIBUTING.zh.md.
