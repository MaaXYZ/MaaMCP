# 为 MaaMCP 做贡献

本文件记录 MaaMCP 的架构、开发命令与贡献准则，面向人类贡献者与 AI agent。

AI agent 还应阅读 [AGENTS.zh.md](AGENTS.zh.md) 中的 agent 专属操作说明。

## 项目概述

MaaMCP 是一个 MCP（Model Context Protocol）服务器，将 MaaFramework 的自动化能力暴露给 AI 助手。它通过 ADB 提供 Android 设备控制，通过窗口句柄提供 Windows 桌面自动化，通过 PlayTools 控制 macOS 上的 PlayCover 应用。

## 开发命令

```bash
# 以开发模式安装依赖
pip install -e .

# 运行 MCP 服务器（标准串行模式）
maa-mcp
# 或
python -m maa_mcp

# 运行 MCP 服务器（流水线模式，带后台截图线程）
maa-mcp-server
# 或
python -m maa_mcp.pipeline_server

# 运行测试
pytest tests/ -v
pytest tests/test_basic.py -v  # 运行特定文件
```

## 提交信息

- 应使用约定式提交（Conventional Commits，如 `fix(jsonc): ...`、`feat(pipeline): ...`、`docs: ...`）。
- AI agent 应添加 `Co-authored-by: Model (thinking level) <noreply@vendor.com>`，注明模型及其思考等级。

## 架构

### 入口点

包在 `pyproject.toml` 中定义了多个入口点：
- `maa-mcp` / `maa_mcp`：标准 MCP 服务器（[__main__.py](maa_mcp/__main__.py)）
- `maa-mcp-server` / `maa_mcp_server`：带多线程后台监控的流水线服务器（[pipeline_server.py](maa_mcp/pipeline_server.py)）

### 核心组件

- __[core.py](maa_mcp/core.py)__：创建 FastMCP 服务器实例、全局注册表（`object_registry`、`controller_info_registry`）和 `ControllerInfo` 数据类
- __[registry.py](maa_mcp/registry.py)__：`ObjectRegistry` 类，用于通过 ID 管理控制器实例
- __[paths.py](maa_mcp/paths.py)__：使用 `platformdirs` 的跨平台数据目录管理

### 模块职责

| 模块 | 用途 |
|------|------|
| `adb.py` | ADB 设备发现（`find_adb_device_list`）和连接（`connect_adb_device`） |
| `playcover.py` | 在 macOS 上连接本机 PlayTools 服务（`connect_playcover`） |
| `win32.py` | Windows 窗口发现（`find_window_list`）和连接（`connect_window`） |
| `vision.py` | 屏幕截图（`screencap`）和 OCR 识别（`ocr`） |
| `control.py` | 输入操作：`click`、`double_click`、`swipe`、`input_text`、`click_key`、`keyboard_shortcut`、`scroll` |
| `resource.py` | 全局 `Resource` / `Tasker` 缓存；多 bundle 资源路径加载；pipeline 节点管理 |
| `download.py` | OCR 模型文件下载工具 |
| `agent_supervisor.py` | __Agent 子进程生命周期管理__（MFAAvalonia 风格）：从 `interface.json` 读 agent 配置、TCP 模式启子进程、Windows JobObject 绑定、stdout/stderr 流式日志、`start` / `stop` / `shutdown_all` API（[设计文档](docs/research/custom-action-support.md)） |
| `pipeline_tools.py` | Pipeline 协议文档、单/多文件 `load_pipeline` 与 `run_pipeline`、`save_pipeline`、`clear_pipeline_resources`、__`stop_pipeline`__（原子地关 Tasker / Agent 子进程 / OCR 循环） |
| `pipeline/` | 流水线模式状态管理和日志 |

### 两种操作模式

1. __串行模式__：同步执行，每个操作等待前一个完成
2. __流水线模式__：多线程模式，后台线程持续截图并缓存在队列中，供主线程处理决策

### 控制器模式

所有设备/窗口控制都通过以下流程：
1. 发现函数返回设备/窗口标识符，PlayCover 则直接传入应用 Bundle ID 和本机 PlayTools 端口
2. 连接函数创建 `AdbController`、`Win32Controller` 或 `PlayCoverController` 实例（来自 `maafw`）并注册到 `object_registry`
3. 操作使用 `controller_id` 在 `object_registry` 中查找控制器
4. `controller_info_registry` 存储每个 `controller_id` 的元数据（控制器类型、连接参数）

### 关键依赖

- `maafw>=5.2.6`：核心自动化框架（MaaFramework）
- `fastmcp>=2.0.0`：MCP 服务器框架
- `opencv-python>=4.0.0`：截图图像处理
- `loguru>=0.7.0`：日志
- `platformdirs>=4.0.0`：跨平台路径

### 多 Pipeline JSON 文件加载

`run_pipeline(controller_id, pipeline_path)` 接受单个路径（`str`）或路径列表（`list[str]`）。多文件场景下，所有文件的节点会被合并到同一全局节点表；节点 `next` 引用在合并后的命名空间内解析（支持跨文件引用）。

冲突处理：

- 默认 `on_conflict="strict"`：检测到任何节点名冲突立即返回错误，不写入 Resource
- `on_conflict="overwrite"`：后加载的整节点覆盖先加载的（MaaFramework 默认行为），冲突节点名会出现在返回的 `result.warnings` 中

加载是原子的：所有预校验（文件存在、JSON 合法、冲突检测）通过后才会调用一次 `Resource.override_pipeline(merged)` 写入 Resource；任何预校验失败都不会污染 Resource。

节点一旦加载会持续驻留到 Resource，直到调用 `clear_pipeline_resources()` 或进程结束。

### JSONC 语法支持（issue #38）

MaaFramework 自带的 pipeline 解析器（meojson 的 `json::parsec`）接受 JSONC，因此 MaaMCP 也必须接受——否则同一份文件在 MaaFramework 能加载、在 MaaMCP 却报解析失败。

[jsonc.py](maa_mcp/jsonc.py) 在 Python 侧复刻了这套语义（不引入任何新依赖）：

- 允许：`//` 行注释、`/* */` 块注释、对象/数组尾逗号（__空__容器里的逗号 `{,}` / `[,]` 仍是语法错误，与 MaaFramework 一致）
- 拒绝（与 MaaFramework 一致）：无引号键、单引号字符串、`NaN` / `Infinity`、重复键、落单的代理字符（如 `"\ud800"`）

生效范围：`load_pipeline` / `run_pipeline` / `benchmark_node` 读取的 pipeline 文件、`save_pipeline` 的 `pipeline_json` 输入字符串（落盘仍是格式化后的标准 JSON，注释丢弃）、以及 agent supervisor 读取的 `interface.json`。

实现要点：先把注释替换成等长空白（保留换行），再剥掉尾逗号，最后交给标准库 `json.loads`。字节偏移保持不变，因此标准库自带的行列号报错可直接对到原文件（文件带 UTF-8 BOM 时位置会偏移一个字符——BOM 在解析前被剥掉）。

三处有意偏离 meojson：

1. 溢出成 `inf` 的数字（`1e999`）会被拒绝——MaaMCP 会把解析结果重新序列化成严格 JSON 再交给 `Resource.override_pipeline`，meojson 按字面量保存能原样往返，我们写回去会是非法的 `Infinity` 字面量。
2. `loads` 接受任意顶层值，而 meojson 只接受对象/数组（调用方仍要求顶层为非空对象）。
3. 顶层值__之后__的尾部残余按错误处理。meojson 的 `skip_whitespace` 把「已到输入末尾」与「注释起始符非法」混为一谈，会静默接受并丢弃尾部残余（如 `/x` 或未闭合的块注释），MaaFramework 继承了这一行为。这一处的方向是「更严」——MaaMCP 不会接受 MaaFramework 拒绝的文件；未闭合注释出现在文档__内部__时两边都拒绝。

`interface.json` 的注意事项：MaaMCP 这里容忍注释，MFAAvalonia 也容忍（Newtonsoft.Json 会跳过注释）。但 MAAGC 自己的 `agent/main.py` 用标准库 `json.load` 读同一个文件来检测版本——带注释的 `interface.json` 会让它记一条异常并回退到版本 `"unknown"`（该值只用来区分 dev 模式与 venv 准备）。依赖 MAAGC 版本检测时，`interface.json` 保持无注释。

### Agent 子进程生命周期（Custom Action 支持）

对于含 `action: "Custom"` 节点的 pipeline（如 MAAGC 的 `TaskProcessor` / `YearlyTaskProcessor`），MaaMCP 启动一个 Python agent 子进程来托管自定义回调，对齐 MFAAvalonia 模式。

__工作流程__：

1. `run_pipeline` 收到 `resource_path` 后，supervisor（[agent_supervisor.py](maa_mcp/agent_supervisor.py)）沿父目录链向上查找含 `agent` 块的 `interface.json`。
2. 若找到：随机生成 8 位 identifier，创建 `AgentClient.create_tcp(0)`（系统分配端口 → identifier 为 `"127.0.0.1:<port>"`），并 bind 到 Resource + Controller + Tasker。
3. agent Python 子进程以 identifier 作为最后位置参数启动（MAAGC `agent/main.py:382` 通过 `sys.argv[-1]` 读）。
4. Windows 上：子进程绑到 `JobObject`（`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`），`taskkill /F` MaaMCP 时 OS 自动连带清理子进程。POSIX 上：`start_new_session=True` + `atexit` 兜底。

__生命周期约束__：

- `run_pipeline` 在 `start_agent=True`（默认）时自动启 agent。
- `stop_pipeline(controller_id)` 原子地：OCR 循环 → `tasker.post_stop()`（有界状态轮询）→ `AgentClient.disconnect()` → 子进程 `terminate()`（3s 宽限）→ `kill()` → 注册表清理。
- 若 3 秒内无法确认原生停止，保留 controller、Tasker 和 Agent 以供重试；返回 `tasker_stopped=false`、`registry_cleaned=false`，停止完成前拒绝新 pipeline 提交。重试时复用未完成的 stop job，不重复投递；若子进程退出无法确认，也保留注册表信息以供重试。
- `atexit` 注册 `agent_supervisor.shutdown_all()` 作为最后兜底。与运行中的 stop 不同，解释器退出后无法重试；若此前清理未确认，将尽力终止仍受管理的 Agent 子进程，但不主动断开可能仍处于活动状态的原生 Tasker。

__Agent 配置 schema__（从 `interface.json` 读）：

```json
{
  "agent": {
    "child_exec": "python",
    "child_args": ["-u", "agent/main.py"],
    "identifier": "可选固定 id",
    "timeout": 30,
    "auto_start": true
  }
}
```

__MCP 工具使用约束（重要）__：AI 在跑完自动启 agent 的 pipeline 后，__必须__调用 `stop_pipeline(controller_id)` 关闭后台 agent 子进程。否则 agent 会一直占着 TCP 端口、CPU 和内存。Windows JobObject 是兜底，不能释放 MaaMCP 侧资源（TCP socket、注册表项、loguru 文件句柄等）。

详细设计思路与 MFAAvalonia 参考见 [docs/research/custom-action-support.md](docs/research/custom-action-support.md) 和 [MFAAvalonia/AgentHelper.cs](https://github.com/MaaXYZ/MFAAvalonia/blob/main/MFAAvalonia/Extensions/MaaFW/AgentHelper.cs)。

## 数据存储

OCR 模型和截图存储在平台特定的目录中：
- Windows：`C:\Users\<user>\AppData\Local\MaaMCP\`
- macOS：`~/Library/Application Support/MaaMCP/`
- Linux：`~/.local/share/MaaMCP/`

## 测试

### 发布前强制验收

PR 和 main 的 CI、正式发布都复用 `.github/workflows/validate-distributions.yml`：从精确提交构建一次 wheel/sdist，核对 metadata、版本与 SHA-256。Windows/Linux/macOS × Python 3.10–3.13 跑全量测试及两个制品的独立安装冒烟。冒烟使用实际 `maa-mcp` / `maa-mcp-server` CLI，验证 MCP stdio 初始化、工具契约、无副作用调用和进程退出，不操作真机。

本地执行强制原生测试（需允许本地 Agent 通信）：

```bash
curl --fail --location --retry 3 https://download.maafw.xyz/MaaCommonAssets/OCR/ppocr_v5/ppocr_v5-zh_cn.zip -o /tmp/maamcp-ocr.zip
MAA_NATIVE_E2E=1 MAA_OCR_MODEL_ARCHIVE=/tmp/maamcp-ocr.zip pytest tests/ -v -rs
python -m build
python scripts/smoke_dist.py --dist-dir dist
```

OCR archive 的固定 SHA-256 由测试校验，缺失或内容变化会令强制验收失败。该模式要求真实 native Pipeline/Agent/OCR 测试，不依赖真实设备；压力测试始终保持显式启用。Windows 本地请使用对应环境变量写法及临时目录。

发布只允许从 main 已包含的 `v*` tag 推送触发 PyPI，并且所有矩阵验收通过后才上传同一份制品；GitHub Release 在 PyPI 成功后创建。Actions 手动运行默认仅验证（不会发布、不会创建 GitHub Release），显式选择 `testpypi` 并提供预发布/dev 版本（例如 `1.4.0rc1`）可进行独立演练，不会向正式 PyPI 发布。


### 压力测试必须显式开启——绝不自动挑窗口

`tests/test_performance_stress.py` 会操作__真实__设备/窗口（点击、滑动、输入文本、按键）。默认整体跳过：需设置 `MAA_STRESS=1`，并用 `MAA_STRESS_DEVICE` / `MAA_STRESS_WINDOW` 显式指定目标。

不要用「取 `find_window_list()[0]`」来"修好"它：桌面窗口列表的第一项通常是用户正在用的编辑器（VS Code），压力测试合成的点击与按键会直接打上去——曾导致一次普通的 `pytest tests/` 把 VS Code 关掉。这与 [win32.py](maa_mcp/win32.py) 里的约定一致：多个窗口时绝不自动选择。

## 本地化

- [CONTRIBUTING.md](CONTRIBUTING.md)：本文档的英文版
- [AGENTS.zh.md](AGENTS.zh.md) / [AGENTS.md](AGENTS.md)：agent 指南（中文 / 英文）

__规则__：更新本文件时，必须同步修改 CONTRIBUTING.md。
