"""Round-trip the same stdin/stdout boundary the offline caller uses."""
import hashlib
import json
import random
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ENTRY = Path(__file__).resolve().with_name("e01.py")


def request():
    bindings = [dict(sourceId=k, assetId=f"db-{i * 7 + 13}",
                     digestRef=hashlib.sha256(k.encode()).hexdigest())
                for i, k in enumerate("abcdefghij")]
    return dict(bindings=bindings, imports=[dict(b, durationUs=2000000) for b in bindings])


class Offline(unittest.TestCase):
    def call(self, body, error=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        proc = subprocess.run([sys.executable, ENTRY], input=data, capture_output=True,
                              cwd=ENTRY.parent.parent, timeout=5)
        self.assertEqual(proc.returncode, 2 if error else 0, proc.stderr)
        self.assertEqual(len(proc.stdout.splitlines()), 1, proc.stderr)
        result = json.loads(proc.stdout)
        if error:
            self.assertEqual(result, {"error": error})
        return result

    def test_shuffled(self):
        body = request()
        by_source = {r["sourceId"]: r["assetId"] for r in body["imports"]}
        original = self.call(body)
        for seed in (42, 91):
            rng = random.Random(seed)
            rng.shuffle(body["imports"])
            rng.shuffle(body["bindings"])
            self.assertEqual(self.call(body), original)
        self.assertEqual(original["decision"]["order"], list("ajgdhi"))
        self.assertEqual([c["assetId"] for c in original["project"]["clips"]], list("ajgdhi"))
        self.assertEqual(original["resolvedClips"], [
            dict(id=k, assetId=by_source[k], inUs=0, outUs=2000000, startUs=n*2000000)
            for n, k in enumerate("ajgdhi")])

    def test_missing_even_dropped(self):
        for name in ("bindings", "imports"):
            body = request()
            del body[name][4]
            self.call(body, "sourceMismatch")

    def test_duplicate(self):
        for name in ("bindings", "imports"):
            for field in ("sourceId", "assetId", "digestRef"):
                body = request()
                body[name][0][field] = body[name][1][field]
                self.call(body, "duplicateBinding")

    def test_swap(self):
        for field in ("sourceId", "assetId", "digestRef"):
            body = request()
            a, b = body["imports"][:2]
            a[field], b[field] = b[field], a[field]
            self.call(body, "bindingMismatch")

    def test_duration_and_digest(self):
        for field, value in (("durationUs", 2000000.0), ("durationUs", 1),
                             ("assetId", "../a"), ("digestRef", "not-a-hash")):
            body = request()
            body["imports"][0][field] = value
            self.call(body, "invalidImport")

    def test_malformed(self):
        for raw in (b'{}{}', b'{"bindings":[],"bindings":[]}', b'\xff', b'null'):
            self.call(raw, "invalidRequest")
        self.call(dict(request(), decision={"order": ["e"]}), "invalidRequest")

    def test_review(self):
        import e01
        with patch.object(e01.director, "project", return_value=([{"id": "E01",
                          "review": [["a", "j"]]}], [])):
            with self.assertRaisesRegex(ValueError, "needsReview"):
                e01.resolve(request())

    def test_example(self):
        example = subprocess.check_output([sys.executable, ENTRY, "--example"], timeout=5)
        self.assertEqual(self.call(example)["decision"]["order"], list("ajgdhi"))
