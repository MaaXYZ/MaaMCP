# Linux 实验 · Pipeline 运行期间的视觉监督与分支学习

实验只在临时 640×320 wlroots 桌面上操作一个 Qt 窗口。MaaMCP 的公开接口、安装依赖和默认服务保持不变。这里直接调用同进程内的 MaaMCP 工具函数和内部 Tasker 停止逻辑。无需启动额外 MCP 服务，不连接日常桌面。

## 要回答的问题

已知流程用右侧 B 打开文件，然后识别左侧 A 上的 Continue 并点击。如果 Continue 换到了右侧，旧图会因模板不匹配而等待。实验检查能否在旧图仍运行时发现偏差、主动停止、从当前状态继续，并让下一次执行直接命中新分支。

- 运行前通过固定的测试操作生成旧路径模板。旧图以外的路径只能从实际接管记录中生成。
- 监督线程在 Tasker 运行时只读控制器的截图缓存，不另发截图或输入。按像素变化更新版本，最多保留一个推理和一个最新候选帧。获取缓存的次数不代表独立截图数。
- Qwen3-VL-2B-Instruct 在 CPU 上做逐帧分类。每帧独立推理，受限解码从三个原生 Token 里取一个。AG、BG 表示 Continue 位于 A、B，GG 表示没有发现。程序将模型建议与原图的目标比较，页面标题、帧版本和任务状态也必须符合条件。过期结果丢弃。
- 运行时只有一张图拥有输入权。停止请求经过控制器生命周期锁和 MaaFramework 的 post_stop。主任务返回后还要读到原生 cancelled，确认任务空闲、已执行的前缀正确。中途不调用会注销控制器的 stop_pipeline。
- 接管重新截图并再次推理。实验仅授权两处标签交换、其余像素不变的已知测试布局。前后结论一致且画面仍有效，才允许点一次。用独立可见回执确认成功。已经发出的点击不能撤销。
- 两次重置后独立接管成功，才能把实测画面、动作和终态编成 Open 的另一个 next。先在原分支和新分支上回放，全部通过后才写 approved.json。新进程只用本地清单和 bundle，原图与新分支均由 MaaFramework 自己识别。
- 测试还包含正常页面、带加载文字的正确页面、短暂换位、1.75 秒短超时、关闭观察器的 12 秒超时和未知弹窗。延长识别等待是为检验主动停止，不是建议通用的生产超时。即使不启用模型，图内的模板门槛仍然有效。

## 运行

在仓库根目录，使用 Linux x86_64、Python 3.12、uv、C/C++17、curl、pkg-config、Wayland、wayland-protocols、wlroots 0.18 开发库和 DejaVu Sans。setup.sh 下载并校验固定版本的 llama.cpp b13909、模型及投影权重。可用 MODEL_ROOT 和 HEADERS_DIR 指定已准备的目录。

```bash
lab=experiments/pipeline_supervisor
uv venv --python 3.12 .venv-lab
py="$PWD/.venv-lab/bin/python"
uv pip install --python "$py" -e . -r "$lab/requirements.txt"
bash "$lab/setup.sh"
bash "$lab/build.sh"
bash "$lab/run-linux.sh" "$py" -B "$lab/demo.py" "$lab/runs/live"
bash "$lab/run-linux.sh" "$py" -B "$lab/demo.py" "$lab/runs/restart" --reuse "$lab/runs/live"
"$py" -B "$lab/verify.py" "$lab/runs" -v
```

输出目录必须是新目录。只读复核 verify.py 需要 NumPy 和 Pillow。运行 --reuse 不需要模型或 bridge.so。仅使用自己生成的本地清单和资源，文件摘要只检查内容是否变化。模板严格依赖渲染字体和布局。

## 结果怎么读

- live/learn1、learn2 的 trace.json 记录观测帧版本、模型分数、请求停止时间、停止确认、原生任务状态和接管点击时间。MaaMCP 可能把已取消任务概括为 done，检查 cancelled 字段。events.json 是独立 Qt 鼠标审计，计时原点在进入单次测试时，略早于监督器计时原点。
- live/bundle/pipeline/Flow.json 和 live/bundle/image 是可复用的识别图。restart 下是未加载模型时两条路径在不同换页延迟下的实际命中。
- 若 CPU 过慢，分类可能晚于任务结束。应保留这个失败结果，不能把自然超时计为主动打断。

这只验证固定应用、一个分叉点和两种布局。没有通用的任务语义推断、多控制器并发安全保证或 Windows 性能结论。Everything-Maa 的探索记录是设计参考，无需把其技能脚本作为运行时依赖。
