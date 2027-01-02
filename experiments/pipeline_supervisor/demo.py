"""Isolated Linux proof: observe, preempt, take over, then replay the learned branch."""

import argparse
import os
import sys
import threading
from pathlib import Path
from time import perf_counter as now
from time import sleep

import numpy as np
from flow import (
    POINT,
    approved,
    bundle,
    graph,
    learn,
    manifest,
    receipt,
    require,
    stable,
    write,
)
from panel import Panel
from PIL import Image
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QApplication
from session import Session
from supervisor import supervise


def reset(win, side, delay, **options):
    config = dict(
        title="Text editor",
        buttons={"A": "Italic", "B": "Open file"},
        transition=True,
        delay=delay,
        next=side,
        **options,
    )
    ack = threading.Event()
    win.switch.emit(config, ack)
    require(ack.wait(2), "panel reset")
    sleep(0.18)


def audit(win, folder, start):
    events = [
        {"ms": round(1000 * (ts - start), 3), "kind": k, "key": v}
        for ts, k, v in list(win.audit)
    ]
    write(folder / "events.json", events)
    require(
        not any(e["kind"] in ("invalid", "premature") for e in events), "invalid input"
    )
    return [e["key"] for e in events if e["kind"].endswith("_hit")]


def seed(out, session, win):
    # Obtain the previously known left-hand route on this run's actual font/rendering stack.
    reset(win, "A", 180)
    start = now()
    first = stable(session, lambda frame: True)
    session.click(POINT["B"])
    second = stable(session, lambda f: not np.array_equal(f[:258], first[:258]))
    session.click(POINT["A"])
    done = stable(session, receipt)
    bundle(
        out / "original",
        {"Open": first, "ContinueLeft": second, "DoneLeft": done},
        graph(),
    )
    require(audit(win, out / "original", start) == ["B", "A"], "bad seed")
    session.install(graph(), out / "original", "Original")
    return second


def replay(out, session, win, name, side, delay, unknown=False):
    folder = out / name
    folder.mkdir()
    reset(win, side, delay, unknown=unknown)
    session.capture()
    start = now()
    result = session.run(1750)
    dt = round(1000 * (now() - start), 3)
    image = session.capture()
    hits = audit(win, folder, start)
    Image.fromarray(image).save(folder / "after.png")
    names = [n["name"] for n in result["nodes"] if n.get("name")]
    write(
        folder / "trace.json",
        {"task": result, "elapsed_ms": dt, "hits": hits, "terminal": receipt(image)},
    )
    print(name, names, hits, dt, flush=True)
    if unknown:
        require(
            not result["success"] and hits == ["B"] and not receipt(image),
            "unknown page",
        )
    else:
        path = (
            ["ContinueLeft", "DoneLeft"]
            if side == "A"
            else ["Recovered", "DoneRecovered"]
        )
        require(
            result["success"]
            and names == ["Entry", "Open"] + path
            and receipt(image)
            and hits == ["B", side],
            "incorrect branch",
        )


def experiment(out, session, win, model):
    reference = seed(out, session, win)
    (expected,) = [
        k
        for k, pt in POINT.items()
        if list(pt) == graph()["ContinueLeft"]["target"][:2]
    ]
    episodes = []
    for name, side, delay, timeout, enabled, revert in [
        ("learn1", "B", 750, 12000, True, 0),
        ("learn2", "B", 4600, 12000, True, 0),
        ("normal", "A", 750, 12000, True, 0),
        ("loading", "A", 750, 12000, True, 7600),
        ("transient", "B", 750, 12000, True, 2300),
        ("short", "B", 750, 1750, True, 0),
        ("unattended", "B", 750, 12000, False, 0),
    ]:
        reset(win, side, delay, revert=revert, loading=name == "loading")
        session.capture()
        folder = out / name
        start = now()
        try:
            result = supervise(
                session, model, folder, reference, expected, timeout, enabled
            )
        finally:
            hits = audit(win, folder, start)
        if name.startswith("learn"):
            require(result["takeover"] and hits == ["B", "B"], "missing recovery")
            episodes.append(folder)
        elif name in ("normal", "loading", "transient"):
            require(
                result["mcp"]["success"]
                and hits == ["B", "A"]
                and not result["stop_confirmed"],
                "false interruption",
            )
        else:
            require(
                not result["stop_confirmed"]
                and not result["mcp"]["success"]
                and hits == ["B"],
                "incorrect control",
            )
    candidate = learn(out / "original", episodes, out / "bundle")
    session.install(candidate, out / "bundle", "Candidate")
    replay(out, session, win, "verify_new", "B", 750)
    replay(out, session, win, "verify_old", "A", 750)
    write(out / "approved.json", {"files": manifest(out / "bundle")})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--reuse", type=Path)
    args = parser.parse_args()
    require(
        os.getenv("WAYLAND_SOCKET") and os.getenv("MAALAB_FDS"),
        "use the private launcher",
    )
    out = args.out
    out.mkdir(parents=True)
    QApplication.setAttribute(Qt.AA_DisableHighDpiScaling)
    app = QApplication(["supervisor-lab"])
    os.environ.pop("WAYLAND_SOCKET", None)
    win = Panel()
    win.showFullScreen()
    status = [2]

    def work():
        try:
            session = Session()
            try:
                if args.reuse:
                    compiled = approved(args.reuse)
                    session.install(compiled, args.reuse / "bundle", "Reload")
                    for j, delay in enumerate([100, 750, 1200]):
                        replay(out, session, win, "branch" + str(j), "B", delay)
                        replay(out, session, win, "original" + str(j), "A", delay)
                    replay(out, session, win, "unknown", "A", 300, unknown=True)
                    require("mm" not in sys.modules, "unexpected model load")
                else:
                    from mm import Model

                    with Model() as model:
                        experiment(out, session, win, model)
            finally:
                write(
                    out / "shutdown.json",
                    dict(model_loaded="mm" in sys.modules, **session.close()),
                )
            status[0] = 0
        finally:
            app.quit()

    worker = threading.Thread(target=work)
    QTimer.singleShot(300, worker.start)
    app.exec_()
    worker.join()
    return status[0]


if __name__ == "__main__":
    sys.exit(main())
