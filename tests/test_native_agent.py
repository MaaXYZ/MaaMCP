"""Real pipeline -> TCP AgentClient -> external Python AgentServer callback."""
import json
import os
import sys
from pathlib import Path

import numpy as np
import pytest

from maa_mcp.agent_supervisor import _agents
from maa_mcp.core import object_registry
from maa_mcp.pipeline_tools import run_pipeline, stop_pipeline
from tests.synthetic_controller import ImageController


@pytest.mark.integration
@pytest.mark.skipif(
    os.environ.get("MAA_NATIVE_E2E") != "1",
    reason="Native Agent gate requires MAA_NATIVE_E2E=1",
)
def test_native_agent_callback_stop_reconnect(isolated_resource, tmp_path):
    run = getattr(run_pipeline, "fn", run_pipeline)
    stop = getattr(stop_pipeline, "fn", stop_pipeline)
    bundle = tmp_path / "bundle"
    pipelines = bundle / "pipeline"
    pipelines.mkdir(parents=True)
    entry = pipelines / "entry.json"
    entry.write_text(json.dumps({"NativeAgentEntry": {
        "recognition": "DirectHit", "action": "Custom", "custom_action": "RecordCallback",
    }}), encoding="utf-8")
    evidence = tmp_path / "callbacks.jsonl"
    script = Path(__file__).parent / "fixtures" / "native_agent.py"
    (bundle / "interface.json").write_text(json.dumps({"agent": {
        "child_exec": sys.executable,
        "child_args": ["-u", str(script.resolve()), str(evidence.resolve())],
        "timeout": 10,
    }}), encoding="utf-8")

    processes = []
    for _ in range(2):
        controller = ImageController(np.zeros((720, 1280, 3), dtype=np.uint8))
        assert controller.post_connection().wait().succeeded
        cid = object_registry.register(controller)
        try:
            result = run(
                cid, str(entry), entry="NativeAgentEntry",
                resource_path=str(bundle), timeout_seconds=15,
            )
            assert isinstance(result, dict) and result["success"], result
            assert result["status"] == "succeeded"
            context = _agents[cid]
            assert context.client.connected
            process = context.process
            processes.append(process)
            assert process.poll() is None
            callbacks = [json.loads(line) for line in evidence.read_text(encoding="utf-8").splitlines()]
            assert callbacks == [dict(pid=p.pid, node="NativeAgentEntry") for p in processes]
        finally:
            outcome = stop(cid)
        assert outcome["tasker_stopped"]
        assert outcome["client_disconnected"] and outcome["process_killed"]
        assert outcome["registry_cleaned"]
        assert not context.client.connected
        assert process.poll() is not None
        assert cid not in _agents
        assert object_registry.get(cid) is None
        assert object_registry.get(f"_tasker_{cid}") is None
