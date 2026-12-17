"""Real subprocess tests using disposable synthetic MOV inputs."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from run import ENC, FF
from streaming import digest


class WorkerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.inputs = self.root / "inputs"
        self.inputs.mkdir()
        self.source = self.inputs / "inA.mov"
        subprocess.run(
            FF
            + [
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x180:rate=25:duration=2",
                "-f",
                "lavfi",
                "-i",
                "sine=r=48000:d=2",
                *ENC,
                "-c:a",
                "pcm_s16le",
                self.source,
            ],
            check=True,
        )
        self.req = {
            "protocol": 1,
            "jobId": "j2",
            "attempt": 1,
            "epoch": 3,
            "revision": "r2",
            "planId": "plan2",
            "profileRef": "synthetic-180p25",
            "limits": {"timeoutSec": 30, "outputBytes": 1000000},
            "inputs": [
                {"assetId": "A", "ref": "inA.mov", "digestRef": digest(self.source)}
            ],
        }

    def call(self, stage, fail=None, attempt=None):
        dest = attempt or Path(tempfile.mkdtemp(dir=self.root))
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                Path(__file__).with_name("worker.py"),
                "--inputs",
                self.inputs,
                "--attempt",
                dest,
            ],
            input=json.dumps(dict(self.req, stage=stage)) + "\n",
            capture_output=True,
            check=False,
            text=True,
            timeout=40,
        )
        self.assertTrue(proc.stdout, proc.stderr)
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(
            [e["type"] for e in events if e["type"] != "progress"],
            ["failed" if fail else "result"],
        )
        event = events[-1]
        self.assertEqual(event["assetIds"], [i["assetId"] for i in self.req["inputs"]])
        for e in events:
            self.assertEqual((e["jobId"], e["epoch"], e["stage"]), ("j2", 3, stage))
        self.assertEqual(proc.returncode == 0, not fail)
        self.assertNotIn(str(self.root), proc.stdout + proc.stderr)
        if fail:
            self.assertEqual(event["code"], fail)
        return dest, event

    def test_round_trip(self):
        _, info = self.call("probe")
        self.assertEqual(info["durationUs"], 2000000)
        self.assertEqual(len(info["streams"]), 2)
        self.inputs, out = self.call("render")
        file = self.inputs / out["outputRef"]
        self.assertEqual(out["digestRef"], digest(file))
        self.req.update(
            inputs=[
                {"assetId": "rendered", "ref": "video.mp4", "digestRef": digest(file)}
            ],
            durationUs=out["durationUs"],
        )
        _, verified = self.call("verify")
        self.assertEqual((verified["frames"], verified["samples"]), (50, 96000))
        self.req["durationUs"] += 40000
        self.call("verify", "TIMELINE_MISMATCH")
        file.write_bytes(file.read_bytes()[: file.stat().st_size // 2])
        self.req["inputs"][0]["digestRef"] = digest(file)
        self.call("verify", "DECODE_FAILED")

    def test_multiple_inputs(self):
        self.req["inputs"].append(dict(self.req["inputs"][0], assetId="B"))
        dest, out = self.call("render")
        self.assertEqual(out["durationUs"], 4000000)
        self.assertEqual([p.name for p in dest.iterdir()], ["video.mp4"])

    def test_cut_and_invalid_ranges(self):
        first = self.req["inputs"][0]
        first.update(inUs=1000000, outUs=2000000)
        _, rendered = self.call("render")
        self.assertEqual(rendered["durationUs"], 1000000)
        for begin, end in [
            (1, 2000000),
            (0, 2040000),
            (0, 0),
            (-40000, 2000000),
            (False, 2000000),
        ]:
            first.update(inUs=begin, outUs=end)
            self.call("render", "INVALID_INTERVAL")
        first.pop("inUs")
        self.call("render", "INVALID_INTERVAL")

    def test_rejections(self):
        self.call("render", "INVALID_ATTEMPT", self.inputs)
        self.req["limits"]["outputBytes"] = 100
        self.call("render", "OUTPUT_LIMIT")
        self.req["inputs"][0]["digestRef"] = "0" * 64
        self.call("probe", "DIGEST_MISMATCH")
        self.req["inputs"][0]["ref"] = "../inA.mov"
        self.call("render", "INVALID_REF")
        self.assertEqual(list(self.inputs.iterdir()), [self.source])


if __name__ == "__main__":
    unittest.main()
