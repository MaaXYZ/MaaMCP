"""Task submission cannot race with teardown or outlive its Tasker ownership."""
import json
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

from maa_mcp import pipeline_tools
from maa_mcp.agent_supervisor import lifecycle_lock, stop
from maa_mcp.core import object_registry


def test_run_submission_is_guarded_but_active_wait_can_be_stopped(monkeypatch, tmp_path):
    cid = object_registry.register(object())
    key = f"_tasker_{cid}"
    path = tmp_path / "pipeline.json"
    path.write_text(json.dumps({"Node": {"recognition": "DirectHit"}}))
    events = []
    entered_setup = threading.Event()
    allow_submission = threading.Event()
    in_wait = threading.Event()
    release_wait = threading.Event()
    stop_requested = threading.Event()
    done = threading.Event()
    tasker = MagicMock()
    success_status = SimpleNamespace(succeeded=True, failed=False, running=False, pending=False, done=True)
    tasker.post_stop.side_effect = lambda: (events.append("stop"), SimpleNamespace(status=success_status))[1]
    object_registry.register_by_name(key, tasker)

    def get_tasker(_):
        entered_setup.set()
        assert allow_submission.wait(3)
        return object_registry.get(key)

    def wait_task(*args):
        in_wait.set()
        assert release_wait.wait(3)
        return SimpleNamespace(status=success_status, task_id=1, nodes=[]), False

    def submit(*args):
        events.append("submit")
        return MagicMock()

    tasker.post_task.side_effect = submit
    monkeypatch.setattr(pipeline_tools, "get_or_create_resource", lambda: SimpleNamespace(override_pipeline=lambda _: True))
    monkeypatch.setattr(pipeline_tools, "get_or_create_tasker", get_tasker)
    monkeypatch.setattr(pipeline_tools, "_wait_task_with_timeout", wait_task)
    run = getattr(pipeline_tools.run_pipeline, "fn", pipeline_tools.run_pipeline)
    outcomes = {}

    def run_worker():
        outcomes["run"] = run(cid, str(path), start_agent=False)

    def stop_worker():
        lock = lifecycle_lock(cid)
        acquired = lock.acquire(blocking=False)
        if acquired:
            lock.release()
        outcomes["submission_guarded"] = not acquired
        stop_requested.set()
        outcomes["stop"] = stop(cid)
        done.set()

    first = threading.Thread(target=run_worker, daemon=True)
    second = threading.Thread(target=stop_worker, daemon=True)
    try:
        first.start()
        assert entered_setup.wait(3)
        second.start()
        assert stop_requested.wait(3)
        assert outcomes["submission_guarded"]
        allow_submission.set()
        assert in_wait.wait(3)
        assert done.wait(3), "stop must not wait for active run_pipeline result"
        assert events == ["submit", "stop"]
        assert outcomes["stop"]["registry_cleaned"]
        assert isinstance(run(cid, str(path), start_agent=False), str)
        assert events == ["submit", "stop"]
    finally:
        allow_submission.set()
        release_wait.set()
        first.join(3)
        second.join(3)
        object_registry.unregister(cid)
        object_registry.unregister(key)
    assert outcomes["run"]["success"]


def test_run_rejects_new_submission_during_unconfirmed_stop(monkeypatch, tmp_path):
    cid = object_registry.register(object())
    key = f"_tasker_{cid}"
    tasker = MagicMock()
    job = tasker.post_stop.return_value
    job.status = SimpleNamespace(succeeded=False, pending=True, running=False)
    object_registry.register_by_name(key, tasker)
    path = tmp_path / "pipeline.json"
    path.write_text(json.dumps({"Node": {"recognition": "DirectHit"}}))
    run = getattr(pipeline_tools.run_pipeline, "fn", pipeline_tools.run_pipeline)
    setup = MagicMock()
    monkeypatch.setattr(pipeline_tools, "get_or_create_resource", setup)
    try:
        outcome = stop(cid, stop_timeout_seconds=0)
        assert not outcome["registry_cleaned"]
        assert "stop_pipeline" in run(cid, str(path), start_agent=False)
        setup.assert_not_called()
        tasker.post_task.assert_not_called()
    finally:
        job.status = SimpleNamespace(succeeded=True, pending=False, running=False)
        assert stop(cid)["registry_cleaned"]


def test_benchmark_does_not_submit_next_iteration_after_stop(monkeypatch, tmp_path):
    cid = object_registry.register(object())
    key = f"_tasker_{cid}"
    tasker = MagicMock()
    tasker.post_stop.return_value.status = SimpleNamespace(succeeded=True)
    object_registry.register_by_name(key, tasker)
    path = tmp_path / "bench.json"
    path.write_text(json.dumps({
        "Entry": {"recognition": "DirectHit", "next": ["Target"]},
        "Target": {"recognition": "OCR", "expected": "X"},
    }))
    monkeypatch.setattr(pipeline_tools, "get_or_create_resource", lambda: SimpleNamespace(override_pipeline=lambda _: True))
    monkeypatch.setattr(pipeline_tools, "get_or_create_tasker", lambda _: object_registry.get(key))
    job = tasker.post_task.return_value
    job.wait.side_effect = lambda: (stop(cid), job)[1]
    job.get.return_value = SimpleNamespace(nodes=[])
    try:
        outcome = pipeline_tools._benchmark_node_impl(cid, str(path), "Target", iterations=2)
        assert isinstance(outcome, str) and "benchmark" in outcome
        tasker.post_task.assert_called_once()
    finally:
        object_registry.unregister(key)
        object_registry.unregister(cid)
