"""Read-only audit of recorded decisions, native tasks and actual Qt hits."""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from flow import approved, digest, learn, load, read, receipt, write


class Audit(unittest.TestCase):
    def setUp(self):
        self.live = ROOT / "live"
        self.restart = ROOT / "restart"
        self.paths = [self.live / name for name in ("learn1", "learn2")]
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def check_clicks(self, folder, expected):
        events = read(folder / "events.json")
        pairs = [
            (e["kind"], e["key"])
            for e in events
            if e["kind"] not in ("arrived", "revert")
        ]
        wanted = []
        for i, button in enumerate(expected):
            wanted.extend(
                [
                    ("down", button),
                    ("up", button),
                    ("old_hit" if i == 0 else "new_hit", button),
                ]
            )
        self.assertEqual(pairs, wanted)
        if len(expected) == 2:
            self.assertEqual(
                [e["kind"] for e in events if e["kind"] != "revert"],
                ["down", "up", "old_hit", "arrived", "down", "up", "new_hit"],
            )

    def test_observations(self):
        for path in self.paths:
            d = read(path / "trace.json")
            self.assertGreaterEqual(len(d["frames"]), 2)
            self.assertGreaterEqual(len(d["observations"]), 2)
            for step in d["observations"]:
                image = load(path / f"view{step['version']}.png")
                self.assertEqual(digest(image), step["hash"])
                if step["token"]:
                    scores = step["ranking"]["scores"]
                    self.assertEqual(max(scores, key=scores.get), step["token"])

    def test_preemption(self):
        for path in self.paths:
            self.check_clicks(path, "BB")
            d = read(path / "trace.json")
            action = d["decision"]
            self.assertTrue(action["running"] and not action["stale"])
            self.assertLess(action["request_ms"], d["budget_ms"])
            self.assertTrue(d["cancelled"] and d["stop_confirmed"] and d["idle"])
            self.assertFalse(d["mcp"]["success"])
            self.assertEqual(d["prefix"], ["Entry", "Open"])
            self.assertLess(d["task_done_ms"], d["takeover"]["click_ms"])
            self.assertTrue(receipt(load(path / "result.png")))

    def test_controls(self):
        for name in ("short", "unattended"):
            path = self.live / name
            d = read(path / "trace.json")
            self.assertFalse(d["cancelled"] or d["stop_confirmed"] or d["takeover"])
            self.assertFalse(d["mcp"]["success"])
            self.check_clicks(path, "B")
        self.assertGreaterEqual(
            read(self.live / "unattended" / "trace.json")["task_done_ms"], 12000
        )
        for name in ("normal", "loading", "transient"):
            path = self.live / name
            d = read(path / "trace.json")
            self.assertTrue(d["mcp"]["success"])
            self.assertFalse(d["stop_confirmed"] or d["takeover"])
            self.check_clicks(path, "BA")
        normal = read(self.live / "loading" / "trace.json")["observations"]
        self.assertTrue(any(o["token"] == "AG" and not o["stale"] for o in normal))

    def test_learn_and_verify(self):
        compiled = learn(self.live / "original", self.paths, self.tmp / "compiled")
        self.assertEqual(compiled, approved(self.live))
        for name, expected in [("verify_new", "BB"), ("verify_old", "BA")]:
            self.check_clicks(self.live / name, expected)
            self.assertTrue(read(self.live / name / "trace.json")["task"]["success"])

    def test_stale_never_promoted(self):
        copy = shutil.copytree(self.paths[1], self.tmp / "copy")
        log = read(copy / "trace.json")
        log["decision"]["stale"] = True
        log["observations"][-1]["stale"] = True
        write(copy / "trace.json", log)
        with self.assertRaises(ValueError):
            learn(self.live / "original", [self.paths[0], copy], self.tmp / "bad")

    def test_duplicate_rejected(self):
        with self.assertRaises(ValueError):
            learn(self.live / "original", self.paths[:1] * 2, self.tmp / "bad")

    def test_corrupt_template_rejected(self):
        copy = self.tmp / "reload"
        shutil.copytree(self.live / "bundle", copy / "bundle")
        shutil.copy(self.live / "approved.json", copy)
        (copy / "bundle/image/Recovered.png").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            approved(copy)

    def test_process_restart(self):
        for root in [self.live, self.restart]:
            end = read(root / "shutdown.json")
            self.assertTrue(end["tasker_stopped"] and end["registry_cleaned"])
            self.assertEqual(end["model_loaded"], root == self.live)
        for j in range(3):
            for key, hits in [("original", "BA"), ("branch", "BB")]:
                path = self.restart / f"{key}{j}"
                self.check_clicks(path, hits)
                d = read(path / "trace.json")
                self.assertTrue(
                    d["task"]["success"] and receipt(load(path / "after.png"))
                )
                expected = (
                    ["Recovered", "DoneRecovered"]
                    if key == "branch"
                    else ["ContinueLeft", "DoneLeft"]
                )
                self.assertEqual(
                    [x["name"] for x in d["task"]["nodes"]],
                    ["Entry", "Open"] + expected,
                )
        unknown = self.restart / "unknown"
        self.check_clicks(unknown, "B")
        self.assertFalse(read(unknown / "trace.json")["task"]["success"])


if __name__ == "__main__":
    ROOT = Path(sys.argv.pop(1))
    unittest.main()
