"""An observer can request a stop. It cannot dispatch pointer input."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import perf_counter as now
from time import sleep

from flow import POINT, digest, expected_button, receipt, require, stable, write
from PIL import Image


def infer(model, image, timestamp, expired=None):
    from vision import encode, predict

    frame = encode(model, image)
    try:
        if expired is not None and expired.is_set():
            return {
                "token": None,
                "encode_ms": [timestamp(t) for t in frame.codec],
                "end_ms": timestamp(),
                "skipped": "changed during encode",
            }
        prediction = predict(model, frame)
        prediction.update(
            encode_ms=[timestamp(t) for t in frame.codec], end_ms=timestamp()
        )
        return prediction
    finally:
        frame.discard()


def supervise(session, model, folder, reference, expected, budget, active=True):
    """Single live task per session. Keep one inference and only the newest pending frame."""
    folder.mkdir()
    start = now()

    def ms(t=None):
        return round(1000 * ((now() if t is None else t) - start), 3)

    frames, observations = [], []
    source = latest = future = decision = None
    seen, consumed = None, 0
    stopped = False
    expired = Event()
    samples = 0
    with (
        ThreadPoolExecutor(1, thread_name_prefix="task") as executor,
        ThreadPoolExecutor(1, thread_name_prefix="vlm") as worker,
    ):
        task = executor.submit(session.run, budget)
        while not task.done():
            sleep(0.025)
            tasker = session.tasker
            if not tasker or not tasker.running or tasker.stopping:
                continue
            image = session.sample()
            samples += 1
            key = digest(image)
            if key != seen:
                expired.set()
                seen = key
                event = {"version": len(frames) + 1, "observed_ms": ms(), "hash": key}
                frames.append(event)
                latest = (event, image)
                Image.fromarray(image).save(folder / f"view{len(frames)}.png")
            if not active:
                continue
            if future and future.done():
                obs = dict(source, **future.result())
                future = None
                observations.append(obs)
                obs["stale"] = consumed != len(frames) or task.done()
                if (
                    obs["stale"]
                    or obs["token"] not in ("AG", "BG")
                    or obs["token"] == expected + "G"
                ):
                    continue
                # Never let a classification of the loading page trigger a stop.
                if not (reference[:95] == image[:95]).all():
                    continue
                decision = obs
                obs["request_ms"] = ms()
                obs["running"] = tasker.running and not task.done()
                stopped = session.stop_current(
                    tasker,
                    task,
                    lambda saved=obs["hash"]: digest(session.sample()) == saved,
                )
                obs["barrier_ms"] = ms()
                if stopped:
                    break
            if future is None and consumed != len(frames):
                source, rgb = latest
                consumed = source["version"]
                expired = Event()
                future = worker.submit(infer, model, rgb, ms, expired)
        expired.set()
        result = task.result(timeout=4)
        finished = ms()
        tasker = session.tasker
        deadline = now() + 2
        while tasker.running or tasker.stopping:
            require(now() < deadline, "native stop did not settle")
            sleep(0.01)
        require(tasker.inited and session.ctrl.connected, "lost controller")
        native = tasker.get_task_detail(result["task_id"]).status
        if future is not None:
            observations.append(dict(source, **future.result(), stale=True))
        names = [n.get("name") for n in result.get("nodes", []) if n.get("name")]
        trace = {
            "budget_ms": budget,
            "task_id": result["task_id"],
            "task_done_ms": finished,
            "frames": frames,
            "samples": samples,
            "observations": observations,
            "expected": expected,
            "decision": decision,
            "stop_confirmed": stopped,
            "idle": True,
            "cancelled": native.cancelled,
            "prefix": names,
            "mcp": result,
            "takeover": None,
        }
        write(folder / "trace.json", trace)
        print(
            folder.name,
            result.get("status"),
            names,
            "cancelled",
            native.cancelled,
            "stop",
            stopped,
            "model",
            [(x["token"], x["stale"]) for x in observations],
            finished,
            flush=True,
        )
        if not stopped:
            return trace
        require(
            native.cancelled and not result["success"] and names == ["Entry", "Open"],
            "completed or ambiguous task, no handoff",
        )
        # After the stop barrier, a separate inference must agree on a fresh, stable image.
        before = stable(session, lambda im: digest(im) == decision["hash"])
        Image.fromarray(before).save(folder / "handoff.png")
        take = worker.submit(infer, model, before, ms).result()
        require(take["token"] == decision["token"], "second look disagrees")
        slot = take["token"][0]
        require(
            expected_button(reference, before, slot),
            "unverified label on changed screen",
        )
        require(
            digest(session.capture()) == digest(before), "screen changed during handoff"
        )
        take["click_ms"] = ms()
        session.click(POINT[slot])
        after = stable(session, receipt)
        take["receipt_ms"] = ms()
        trace["takeover"] = take
        Image.fromarray(after).save(folder / "result.png")
        write(folder / "trace.json", trace)
        return trace
