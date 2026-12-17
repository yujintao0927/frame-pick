import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from director import INPUT, project, read_inputs

HERE = Path(__file__).resolve().parent


class ClipExperiment(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manifest = json.loads((HERE / "e01-sources.json").read_text(encoding="utf8"))
        self.candidates, _ = project(read_inputs(INPUT), "B1")
        self.row = next(r for r in self.candidates if r["id"] == self.manifest["id"])
        self.output = self.root / "project.json"

    def run_cli(self, error=None):
        manifest = self.root / "manifest.json"
        candidates = self.root / "B1.jsonl"
        manifest.write_text(json.dumps(self.manifest), encoding="utf8")
        candidates.write_text("\n".join(map(json.dumps, self.candidates)), encoding="utf8")
        result = subprocess.run([sys.executable, HERE / "clips.py", candidates, self.output,
                                 "--manifest", manifest], capture_output=True, text=True)
        if error:
            self.assertEqual(result.returncode, 2)
            self.assertIn(error, result.stderr)
            self.assertFalse(self.output.exists())
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(self.output.read_text(encoding="utf8"))["clips"]

    def test_full_sources(self):
        clips = self.run_cli()
        self.assertEqual([c["assetId"] for c in clips], list("ajgdhi"))
        self.assertEqual([c["startUs"] for c in clips], list(range(0, 12000000, 2000000)))
        self.assertTrue(all((c["inUs"], c["outUs"]) == (0, 2000000) for c in clips))

    def test_missing(self):
        for field in ("inUs", "outUs", "durationUs", "assetId"):
            with self.subTest(field=field):
                source = self.manifest["sources"]["j"]
                value = source.pop(field)
                self.run_cli("missingEvidence")
                source[field] = value

    def test_bounds(self):
        for field, value in (("inUs", -1), ("outUs", 2000001), ("outUs", 0),
                             ("inUs", False), ("outUs", 1.5), ("durationUs", 0)):
            with self.subTest(field=field, value=value):
                source = self.manifest["sources"]["a"]
                original = source[field]
                source[field] = value
                self.run_cli("invalidInterval")
                source[field] = original

    def test_review_blocks_whole_export(self):
        self.row["review"] = [self.row["order"][:2]]
        del self.row["order"][:2]
        self.run_cli("needsReview")

    def test_wrong_source(self):
        self.manifest["sources"]["g"]["assetId"] = "f"
        self.run_cli("sourceMismatch")

    def test_missing_source(self):
        del self.manifest["sources"]["d"]
        self.run_cli("sourceMismatch")

    def test_partial_take(self):
        self.manifest["sources"]["a"]["inUs"] = 40000
        self.run_cli("fixtureMismatch")

    def test_duplicate_candidate(self):
        self.candidates.append(self.row)
        self.run_cli("candidateCount")

    def test_stale(self):
        self.row["metadata"]["inputDigest"] = "other"
        self.run_cli("candidateMismatch")

    def test_wrong_order(self):
        self.row["order"].reverse()
        self.run_cli("candidateMismatch")
