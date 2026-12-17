"""Read-only E01 mapping controls. No player, file lookup or project commands."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from caption_checks import check_captions
from e01_checks import check_e01
from source_context_checks import locate

ROOT = Path(__file__).resolve().parent


def load(name):
    return json.loads((ROOT / name).read_text(encoding="utf8"))


class Mapping(unittest.TestCase):
    def setUp(self):
        self.data = load("e01.json")
        self.words = load("captions.json")
        check_e01(self.data)
        check_captions(self.words, self.data)
        self.project = self.data["editedProject"]
        self.anchor = dict(projectId="synthetic-E01", revision="r2", sourceId="a",
                           assetId="db-13", clipId="a", transcriptRef="mock-a")
        self.before = deepcopy(self.data)

    def resolve(self, word=None, **changes):
        return locate(self.data, self.project, self.words, dict(self.anchor, **changes), word)

    def test_no_timing_uses_retained_instance(self):
        self.assertEqual(self.resolve(), (0, 1000000))
        self.assertEqual(self.resolve(sourceId="j", assetId="db-76", clipId="j",
                                      transcriptRef="mock-j"), (1000000, 3000000))
        self.assertEqual(self.data, self.before)

    def test_word_rebased_only_after_fresh_selection(self):
        self.assertEqual(self.resolve("cv"), (0, 400000))
        self.project = self.data["project"]
        self.assertEqual(self.resolve("cv", revision="r1"), (1000000, 1400000))
        self.assertEqual(self.data, self.before)

    def test_deleted_and_crossing_never_clamped(self):
        self.assertEqual(self.resolve("sent"), "source-only")
        self.words = self.words["cross"]
        self.assertEqual(self.resolve("sent", transcriptRef="mock-a-cross"), "source-only")
        with self.assertRaisesRegex(ValueError, "^TRANSCRIPT$"):
            self.resolve("sent")

    def test_no_guessing(self):
        for change, reason in [
            (dict(projectId="demo-order"), "PROJECT"), (dict(revision="r1"), "REVISION"),
            (dict(transcriptRef="mock-31"), "TRANSCRIPT"), (dict(clipId=None), "INSTANCE"),
            (dict(clipId="j"), "INSTANCE"), (dict(assetId="db-76"), "BINDING"),
            (dict(sourceId="f", assetId="db-48", clipId="f"), "ACCESS"),
            (dict(word="missing"), "WORD"), (dict(word="job"), "WORD"),
        ]:
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "^"+reason+"$"):
                self.resolve(**change)
        self.assertEqual(self.data, self.before)

    def test_revoked_even_for_deleted_word(self):
        item = next(a for a in self.data["current"] if a["assetId"] == "db-13")
        for change in [dict(canRead=False), dict(canRead=1), dict(permissionVersion=99),
                       dict(verificationEpoch=99), dict(verification={})]:
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "^ACCESS$"):
                item.update(change)
                self.resolve("sent")
            item.update(next(a for a in self.before["current"] if a["assetId"] == "db-13"))

    def test_repeated_source_uses_explicit_instance(self):
        first = self.project["clips"][0]
        self.project = dict(self.project, clips=[first, dict(first, id="again", startUs=1000000)])
        with self.assertRaisesRegex(ValueError, "^TRANSCRIPT$"):
            self.resolve("cv", clipId="again")
        self.words["references"] += [dict(r, clipId="again") for r in self.words["references"]
                                     if r["clipId"] == "a"]
        self.assertEqual(self.resolve("cv", clipId="again"), (1000000, 1400000))
        self.assertEqual(self.resolve("cv"), (0, 400000))
        self.project["clips"][1]["id"] = "a"
        with self.assertRaisesRegex(ValueError, "^INSTANCE$"):
            self.resolve("cv")

    def test_untimed_word_and_partial_timing(self):
        cv = next(w for w in self.words["words"] if w["id"] == "cv")
        del cv["begin"]
        with self.assertRaisesRegex(ValueError, "^RANGE$"):
            self.resolve("cv")
        del cv["end"]
        self.assertEqual(self.resolve("cv"), (0, 1000000))

    def test_invalid_times_do_not_fall_back(self):
        cv = next(w for w in self.words["words"] if w["id"] == "cv")
        for start, stop in [(True, 100), (-1, 1), (10, 10), (0, 2000001)]:
            with self.subTest(start=start), self.assertRaisesRegex(ValueError, "^RANGE$"):
                cv.update(begin=start, end=stop)
                self.resolve("cv")


if __name__ == "__main__":
    unittest.main()
