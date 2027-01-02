# AGENTS.zh.md

面向在本仓库工作的 AI agent 的指南。
架构、开发命令与测试规则见 [CONTRIBUTING.zh.md](CONTRIBUTING.zh.md)。

## AI 工作笔记

给在本项目工作的 AI 助手（Claude Code 等）的提醒。__工具级细节写在工具描述里__——本节只放跨工具的共性经验。

### AI 调工具速度基线（单次完整循环：click→验证→input）

- 最佳：5–10 s/步
- 正常：10–20 s/步
- 异常：>30 s/步 → 自查：是不是在啰嗦/重复验证/等错了东西

提速手段（按收益排序）：

1. 同轮 batch 并行发工具调用
2. 跳过中间验证（click → input 中间不夹 screencap/ocr）
3. 别复述显而易见的事；每个动作一句话结论
4. 不确定__直接问用户__，别自己磨蹭 5 s

### 测试方法论 checklist

下任何结论前先自查：

- [ ] "测什么、控什么变量"——__动手前__就明确
- [ ] 只读或可安全重置的测试至少重复 2–3 次；有副作用的操作（如 `click`、`input_text`）在未显式重置状态或未经用户确认前不要重复；单次永远不能下结论
- [ ] 独立信号验证（screencap + ocr 对比），不靠脑补"应该在这"
- [ ] 每步操作后问"是不是我之前的步骤污染了"
- [ ] 反事实思考："下拉可能不 click 也弹吗？""文本可能之前就在那吗？"
- [ ] "API 返回 True" ≠ "动作视觉生效"——永远别只信 API

### MaaMCP 工具行为注记（项目特定）

- __`ocr` / `screencap` 支持 `region=(x,y,w,h)`__：region 使用控制器完整截图坐标。OCR 使用 `JOCR(roi=...)`，框架自动补回原点；不要将 roi 重复赋给 roi_offset。
- __统一坐标基准__：Win32/ADB/PlayCover 默认短边 720，连接参数 `target_short_side` 可选其他正整数或 `None`（原尺寸）。`screencap` 默认 `resolution=None`，保留控制器截图尺寸；OCR、动作和 Pipeline 坐标均服从该控制器。非 720 模式不会自动适配既有 720p 模板及 ROI。
- __裁图/缩放后的定位__：`screencap(..., include_metadata=True)` 返回 `path`、`coordinate_size`、`image_size` 和 `image_to_controller`。图中 `(u,v)` 换算为 `(u*sx+ox,v*sy+oy)` 后取整再操作。默认仍返回路径字符串；元数据中的 `path` 可直接传给 `save_captured_image`。
- __Win32 `click` 对 Chromium/Electron 窗口可能静默失效__——PostMessage 鼠标消息被 Chromium 丢，API 返回 True 但界面无变化。键盘消息（`post_input_text` / `post_key_*`）仍能正常投递（Chrome 内部对键盘消息更宽松）。完整说明在工具描述里。
- __`input_text` 需要目标已聚焦__——它把字符投到当前焦点元素。`click` 失败没建立焦点的话，`input_text` 会投到错误位置。正确顺序：`click(target)` → `input_text(text)` __紧接__，中间不夹 screencap/ocr。
- __Controller 有生命周期__——系统跨天 / Chrome 重启 / 休眠唤醒后，`controller_id` 失效。症状：所有操作静默返回 None/False。处理：重新 `find_window_list()` + `connect_window()`。
- __别把"测试污染"误判成"工具 bug"__——工具用过一次后又失败，先检查测试状态（是否切窗、是否手动操作、controller 是否失效），再怀疑工具本身。
- __`save_captured_image` 写入项目 bundle，不是 MaaMCP 数据目录__——目标是 `<bundle_root>/image/<子分类>/<元素名>.png`（TemplateMatch 的 `template` 字段读取路径）。`bundle_root` 是传给 `Resource.post_bundle()` 的目录：MAAGC 是 `assets/resource/base/`；MaaFramework sample 是 `<repo>/sample/resource`。默认 `overwrite=False` 保护已有模板，更新时显式传 `True`。
- __`benchmark_node` 测的是 wall-clock，不是单节点耗时__——返回的 `latency_ms` 是 `post_task → TaskDetail` 总耗时，含 entry 识别开销（~50-200ms）。想估节点本身耗时减掉这段基线。`mean_score=None` 且 `successes=0` 表示一次都没命中——通常是阈值/ROI/模板漂移的信号。
- __`run_pipeline` / `benchmark_node` 支持单次 `pipeline_override`__——字段级节点覆盖，直接传给 `post_task`（与 interface.json 的 `pipeline_override` 同机制）：单节点验证时收紧 `roi`、调 `expected`/`threshold`/`timeout`，不用改 pipeline 文件。只对单次运行生效——Resource 不被污染。覆盖的节点名若不在已加载文件中会出现在 `warnings`（拼错节点名时覆盖静默不生效，记得检查）。`benchmark_node` 拒绝覆盖 entry/target 的 `next`（会破坏隔离链路）。
- __`run_pipeline` 支持工具侧 `timeout_seconds`__——轮询任务状态，超时调 `post_stop()`，返回 `status="timeout"` + 部分节点详情，不再无限阻塞 MCP 调用（识别不命中的节点会烧满自己的 `timeout`，默认 20s）。注意：MaaFramework 把被 stop 的任务自身 status 标记为 succeeded——工具显式报 `"timeout"`，不信任它。单节点验证建议 5-15s；`None`（默认）保持旧的不限时行为。

### Pipeline 节点调参循环

TemplateMatch / OCR / ColorMatch 节点不稳定时，按这个循环迭代（issue #36 item #4）：

1. `screencap(cid)` → Read 源帧，目视定位目标 region
2. `screencap(cid, region=(x, y, w, h))` → 只裁那块
3. Read 裁图 → 视觉确认是不是预期元素
4. `save_captured_image(cropped_path, bundle_root, subcategory, name)` → 提到 TemplateMatch 模板
5. pipeline JSON 里写：`"recognition": "TemplateMatch", "template": "<subcategory>/<name>.png"`
6. `benchmark_node(cid, pipeline_path, node=<name>, iterations=10..50)` → 看 `mean_score`、`latency_ms`、`all_results_samples`
7. `mean_score < 0.85` 或 `successes < iterations`：收紧 ROI（缩 `region`）、抬高 `threshold`、或重新截一张更准的模板——先用 `pipeline_override={"<name>": {"roi": [...], "threshold": ...}}` 免改文件试参，确定后再把最终值写回 pipeline JSON
8. 重复 2-7 直到稳定

MaaMCP 侧 pipeline infra 集成测试见 `tests/test_dbg_pipeline.py`（原生 `CustomController`，不依赖调试 DLL）。强制原生测试模式 `MAA_NATIVE_E2E=1` 要求 `MAA_OCR_MODEL_ARCHIVE` 指向官方 SHA-256 固定的 `ppocr_v5-zh_cn.zip`，并运行真实 TCP Agent 回调/停止/重连测试；模型缺失或校验失败即测试失败。


## 本地化

- [AGENTS.md](AGENTS.md)：本文档的英文版

__规则__：更新本文件时，必须同步修改 AGENTS.md。
