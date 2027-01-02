"""Narrow learning contract for the laboratory's two-button workflow."""

import hashlib
import json
from dataclasses import asdict
from time import perf_counter, sleep

import numpy as np
from PIL import Image

POINT = {"A": (164, 177), "B": (474, 177)}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, obj):
    path.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2, default=asdict) + "\n",
        encoding="utf-8",
    )


def load(path):
    with Image.open(path) as im:
        require(im.size == (640, 320) and im.mode == "RGB", "unexpected frame")
        return np.asarray(im).copy()


def digest(image):
    return hashlib.sha256(image.tobytes()).hexdigest()


def receipt(image):
    return bool(np.all(image[270:298, 24:52] == [26, 154, 76]))


def expected_button(reference, image, slot):
    # Gate only the post-stop input. The observer never sees this comparison.
    if slot != "B" or image.shape != reference.shape:
        return False
    # Controlled fixture only. Both labels must have traded places and all
    # other pixels must still match the intended page before we can click.
    flipped = reference.copy()
    flipped[162:241, 20:310] = reference[162:241, 330:620]
    flipped[162:241, 330:620] = reference[162:241, 20:310]
    return np.array_equal(flipped, image)


def stable(session, predicate):
    deadline = perf_counter() + 2.5
    previous = None
    while perf_counter() < deadline:
        image = session.capture()
        if predicate(image) and np.array_equal(image, previous):
            return image
        previous = image
        sleep(0.06)
    raise TimeoutError("no confirmed feedback; input will not be repeated")


def graph(alternate=None):
    def node(name, successors, button=None):
        data = {
            "pre_delay": 0,
            "post_delay": 0,
            "rate_limit": 50,
            "timeout": 1750,
            "next": successors,
            "on_error": [],
            "action": "DoNothing",
            "recognition": "DirectHit",
        }
        if name:
            data.update(
                recognition="TemplateMatch",
                template=name + ".png",
                threshold=0.9999,
                roi=[0, 0, 640, 320],
            )
        if button:
            data.update(
                action="Click", target=[*POINT[button], 1, 1], target_method="Center"
            )
        return data

    edges = ["ContinueLeft"]
    result = {
        "Entry": node(None, ["Open"]),
        "Open": node("Open", edges, "B"),
        "ContinueLeft": node("ContinueLeft", ["DoneLeft"], "A"),
        "DoneLeft": node("DoneLeft", []),
    }
    if alternate:
        require(alternate == "B", "branch must differ from the original slot")
        edges.append("Recovered")
        result["Recovered"] = node("Recovered", ["DoneRecovered"], alternate)
        result["DoneRecovered"] = node("DoneRecovered", [])
    return result


def bundle(folder, images, data):
    (folder / "image").mkdir(parents=True)
    (folder / "pipeline").mkdir()
    for name, image in images.items():
        Image.fromarray(image).save(folder / "image" / (name + ".png"))
    write(folder / "pipeline" / "Flow.json", data)


def learn(base, episodes, output):
    """Only matching end-to-end recoveries may extend the graph."""
    require(len(episodes) >= 2, "two successful recoveries required")
    original = {
        n: load(base / "image" / (n + ".png"))
        for n in ("Open", "ContinueLeft", "DoneLeft")
    }
    identities, paths = set(), set()
    for folder in episodes:
        log = read(folder / "trace.json")
        decision = log["decision"]
        identities.add(log["task_id"])
        require(
            log["task_id"] == log["mcp"]["task_id"]
            and not log["mcp"]["success"]
            and decision in log["observations"]
            and not decision["stale"]
            and decision["running"]
            and log["expected"] == "A",
            "invalid stop evidence",
        )
        require(
            decision["end_ms"]
            <= decision["request_ms"]
            <= decision["barrier_ms"]
            <= log["task_done_ms"]
            < log["takeover"]["click_ms"]
            < log["takeover"]["receipt_ms"],
            "handoff out of order",
        )
        observed = load(folder / f"view{decision['version']}.png")
        require(digest(observed) == decision["hash"], "observation changed")
        require(
            log["stop_confirmed"]
            and log["cancelled"]
            and log["idle"]
            and log["prefix"] == ["Entry", "Open"],
            "not a confirmed interruption",
        )
        before, after = load(folder / "handoff.png"), load(folder / "result.png")
        slot = decision["token"][0]
        require(
            decision["token"] == log["takeover"]["token"]
            and decision["token"] in ("AG", "BG")
            and slot in POINT
            and slot != log["expected"]
            and decision["hash"] == digest(before),
            "stale or inconsistent decision",
        )
        require(
            expected_button(original["ContinueLeft"], before, slot)
            and receipt(after)
            and np.array_equal(before[:260], after[:260]),
            "incorrect target or result",
        )
        paths.add((digest(before), slot, digest(after)))
    require(
        len(identities) == len(episodes) and len(paths) == 1,
        "duplicate or conflicting traces",
    )
    extended = graph(slot)
    bundle(output, dict(original, Recovered=before, DoneRecovered=after), extended)
    return extended


def manifest(folder):
    return {
        str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


def approved(root):
    folder = root / "bundle"
    data = read(folder / "pipeline" / "Flow.json")
    require(data == graph("B") and next(iter(data)) == "Entry", "unexpected graph")
    files = manifest(folder)
    allowed = {"pipeline/Flow.json"} | {
        "image/" + n["template"] for n in data.values() if "template" in n
    }
    require(
        set(files) == allowed and files == read(root / "approved.json")["files"],
        "modified bundle",
    )
    return data
