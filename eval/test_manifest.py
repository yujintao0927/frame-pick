import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SAMPLE = ROOT / "tests" / "w02.json"


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(SAMPLE.read_text(encoding="utf8"))
        self.first, self.variant, self.other = self.data["sources"]
        self.grant = self.data["grants"][0]

    def check(self, error=None):
        from manifest import validate
        if error:
            with self.assertRaisesRegex(ValueError, error):
                validate(self.data, date(2026, 12, 17))
        else:
            self.assertEqual(validate(self.data, date(2026, 12, 17)),
                             {"sources": 3, "groups": 2, "intervals": 3})

    def test_valid_and_independent_holdout(self):
        self.check()
        self.other["split"] = "holdout"
        self.check()

    def test_cross_split(self):
        for split in ("holdout", "regression"):
            self.variant["split"] = split
            self.check("split_conflict")

    def test_relabelled_variant(self):
        self.variant["episodeGroup"] = self.other["episodeGroup"]
        self.variant["split"] = self.other["split"]
        self.variant["familyId"] = self.other["familyId"]
        self.check("parent_group")

    def test_same_script_or_bytes(self):
        self.other["familyId"] = self.first["familyId"]
        self.check("family_conflict")
        self.other["familyId"] = "ffffffff"
        self.other["sha256"] = self.first["sha256"]
        self.data["grants"][2]["sha256"] = self.first["sha256"]
        self.check("digest_conflict")

    def test_missing_grant(self):
        self.data["grants"].pop(1)
        self.check("unauthorized")

    def test_ambiguous_or_incomplete_consent(self):
        self.data["grants"].append(dict(self.grant, status="revoked"))
        self.check("duplicate_grant")
        self.data["grants"].pop()
        del self.grant["localEvaluation"]
        self.check("unauthorized")

    def test_duplicate_source(self):
        self.data["sources"].append(self.first)
        self.check("duplicate_source")

    def test_source_bounds(self):
        self.first["intervals"][0]["outUs"] = self.first["durationUs"] + 1
        self.check("interval")

    def test_authorization(self):
        for field, bad in [("localEvaluation", False), ("localEvaluation", 1),
                           ("localEvaluation", "true"), ("status", "revoked"),
                           ("expiresOn", "2026-12-17"), ("expiresOn", "2026-01-01"),
                           ("generation", 2), ("generation", True), ("sha256", "e" * 64)]:
            with self.subTest(field=field, bad=bad):
                old = self.grant[field]
                self.grant[field] = bad
                self.check("unauthorized")
                self.grant[field] = old

    def test_parent_chain(self):
        self.first["parentId"] = self.variant["sourceId"]
        self.check("cycle")
        self.first["parentId"] = "ffffffff"
        self.check("unknown_parent")

    def test_invalid_interval(self):
        span = self.first["intervals"][0]
        for value in (-1, False, span["outUs"], span["outUs"] + 1):
            span["inUs"] = value
            self.check("interval")

    def test_no_sensitive_output(self):
        self.first["filename"] = "private-name"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "private-name.json"
            path.write_text(json.dumps(self.data), encoding="utf8")
            result = subprocess.run([sys.executable, str(ROOT / "manifest.py"), str(path)],
                                    capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(b"private-name", result.stderr + result.stdout)
            self.assertFalse(result.stdout)
