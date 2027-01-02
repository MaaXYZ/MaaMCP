# AGENTS.md

Guidance for AI agents working with MaaMCP.
See [CONTRIBUTING.md](CONTRIBUTING.md) for architecture, development commands, and testing rules.

## AI Working Notes

Notes for AI agents (Claude Code, etc.) working in this project. Tool-level details live in the tool descriptions themselves; this section captures cross-cutting patterns.

### Tool call pace baseline (one cycle: click → verify → input)

- Best: 5–10 s/step
- Normal: 10–20 s/step
- Anomaly: >30 s/step → reflect: am I over-explaining, re-verifying, or waiting on the wrong thing?

Speedup tactics (in order of impact):

1. Batch parallel tool calls in one round
2. Skip intermediate verification (click → input without `screencap/ocr` between)
3. Don't re-state what's already obvious; one-line conclusion per action
4. When uncertain, __ask the user__, don't self-argue for 5 s

### Testing methodology checklist

Before drawing any conclusion from a tool call, verify:

- [ ] "What am I measuring + which variable am I controlling?" — defined before running
- [ ] Repeated at least 2–3 times for read-only or safely resettable tests; never repeat side-effecting actions (e.g. `click`, `input_text`) without an explicit state reset or user confirmation; a single pass never concludes
- [ ] Verified with independent signal (e.g. `screencap` + `ocr`), not by guessing "should be here"
- [ ] Between each step, asked "did my prior step contaminate this one?"
- [ ] Interpreted results counterfactually: "could the dropdown have appeared without my click?" / "could the text have been there from a prior test?"
- [ ] "API returned True" ≠ "action took effect visually" — never trust API alone for visual state

### MaaMCP tool behavior notes (project-specific)

- __`ocr` / `screencap` accept `region=(x,y,w,h)`__: regions use full controller screenshot coordinates. OCR uses `JOCR(roi=...)`; the framework restores the origin automatically. Do not repeat roi in roi_offset.
- __Shared coordinate basis__: Win32/ADB/PlayCover default to a 720-pixel short side. Connection parameter `target_short_side` accepts another positive integer or `None` (native size). `screencap` defaults to `resolution=None`, preserving controller image dimensions. OCR, actions, and Pipelines use that controller's coordinates. Non-720 modes do not automatically adapt existing 720p templates or ROIs.
- __Locating targets after cropping/resizing__: `screencap(..., include_metadata=True)` returns `path`, `coordinate_size`, `image_size`, and `image_to_controller`. Map image point `(u,v)` to `(u*sx+ox,v*sy+oy)` and round before acting. The default return remains a path string; metadata's `path` can be passed to `save_captured_image`.
- __Win32 `click` on Chromium/Electron windows can silent-fail__ — PostMessage mouse events are dropped, API returns True but no visual change. Keyboard events (`post_input_text`, `post_key_*`) still work because Chrome's keyboard handler is more lenient. Tool description has the full caveat.
- __`input_text` requires target focus__ — it sends keyboard events to the focused element. If `click` failed to focus, `input_text` lands elsewhere. Sequence: `click(target)` → `input_text(text)` in __immediate succession__, no `screencap/ocr` between.
- __Controller has a lifecycle__ — system cross-day, Chrome restart, or sleep/wake invalidates `controller_id`. Symptom: all operations return `None`/`False` silently. Fix: re-call `find_window_list()` + `connect_window()`.
- __Don't conflate "test contamination" with "tool bug"__ — if a tool worked once and then fails, check the test state before assuming the tool is broken. Window switching, manual user interaction between calls, and stale controllers are common contamination sources.
- __`save_captured_image` writes into project bundle, not MaaMCP data dir__ — destination is `<bundle_root>/image/<subcategory>/<name>.png` (the path TemplateMatch's `template` field reads from). `bundle_root` is the directory passed to `Resource.post_bundle()`. For MAAGC it's `assets/resource/base/`; for MaaFramework sample it's `<repo>/sample/resource`. Default `overwrite=False` protects existing templates — pass `True` explicitly when updating.
- __`benchmark_node` measures wall-clock, not per-node timing__ — returned `latency_ms` is full `post_task → TaskDetail` time, including entry recognition overhead (~50-200ms). For per-node estimate subtract that baseline. `mean_score=None` with `successes=0` means the node never hit — threshold/ROI/template mismatch.
- __`run_pipeline` / `benchmark_node` accept per-run `pipeline_override`__ — field-level node overrides passed to `post_task` (same mechanism as interface.json's `pipeline_override`): tighten `roi`, tweak `expected`/`threshold`/`timeout` for single-node verification without editing pipeline files. Applies to one run only — the Resource is untouched. Node names not present in the loaded files show up in `warnings` (typo'd names silently no-op, so check them). `benchmark_node` rejects overriding `next` on entry/target (would break its isolation chain).
- __`run_pipeline` supports tool-side `timeout_seconds`__ — polls the task and calls `post_stop()` on expiry, returning `status="timeout"` + partial node details instead of blocking the MCP call indefinitely (a node that never matches burns its own `timeout`, 20s by default). Note: MaaFramework marks a stopped task's own status as succeeded — the tool reports `"timeout"` explicitly instead of trusting it. Recommended 5-15s for single-node verification; `None` (default) keeps the old unbounded behavior.

### Pipeline node tuning loop

When a TemplateMatch / OCR / ColorMatch node isn't reliable, iterate this loop (issue #36 item #4):

1. `screencap(cid)` → Read source frame, visually locate target region
2. `screencap(cid, region=(x, y, w, h))` → crop just that region
3. Read cropped image → confirm it's the intended element
4. `save_captured_image(cropped_path, bundle_root, subcategory, name)` → promote it to a TemplateMatch template
5. In pipeline JSON: `"recognition": "TemplateMatch", "template": "<subcategory>/<name>.png"`
6. `benchmark_node(cid, pipeline_path, node=<name>, iterations=10..50)` → inspect `mean_score`, `latency_ms`, `all_results_samples`
7. If `mean_score` < 0.85 or `successes < iterations`: tighten ROI (smaller `region`), raise `threshold`, or refresh the template with a fresh capture — try candidate values via `pipeline_override={"<name>": {"roi": [...], "threshold": ...}}` first (no file edits), then write the winning values back into the pipeline JSON
8. Repeat 2-7 until stable

For MaaMCP-side pipeline infra testing, see `tests/test_dbg_pipeline.py` (native `CustomController`, no debug DLL required). The mandatory native test profile `MAA_NATIVE_E2E=1` requires `MAA_OCR_MODEL_ARCHIVE` pointing to the official SHA-256-pinned `ppocr_v5-zh_cn.zip` and runs the real TCP Agent callback/stop/reconnect test; missing or invalid model input fails the gate.


## Localization

- [AGENTS.zh.md](AGENTS.zh.md): Chinese version of this document

__Rule__: When updating this file, always sync changes to AGENTS.zh.md.
