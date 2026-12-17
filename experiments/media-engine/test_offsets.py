"""Independent decoded oracles for the nonzero-origin experiment. Run without -O."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np
from offsets import (
    Clock,
    assemble,
    audio_samples,
    fixtures,
    plan,
    render_master,
    signal,
)
from streaming import validate
from timeline import Clip, sequence, tick


class OffsetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix="fp-origins-"))
        print(cls.work, flush=True)
        cls.clips = sequence(
            Clip("a", "a", 17000, 1033335), Clip("b", "b", 16335, 1000000)
        )
        cls.files = fixtures(cls.work)

    def test_common_origin(self):
        # Frame zero of each stream carries a real barcode. None is an explicit black wait.
        first = [None] + [("a", n - 1 if n % 5 == 4 else n) for n in range(1, 26)]
        expected = first + [None] + [("b", n) for n in range(23)]
        # A's first 125 ms have no audio, 17 ms removed. B starts at source sample 785.
        pcm = np.concatenate(
            [np.zeros(5184, dtype="<i2"), signal("a")[:43601], signal("b")[785:48000]]
        )
        self.assertEqual(len(pcm), 96000)
        for profile in ("preview", "export"):
            with self.subTest(profile=profile):
                frames, samples = assemble(
                    self.work, profile, self.files[profile], self.clips
                )
                self.assertEqual(frames, expected)
                np.testing.assert_array_equal(samples, pcm)
                receipt = json.loads((self.work / (profile + ".json")).read_text())
                self.assertEqual(receipt["sampleBoundaries"], [0, 48785, 96000])
                self.assertEqual(receipt["frameBoundaries"], [0, 26, 50])
                self.assertEqual(receipt["firstSignal"], 5184)
        # Rounding durations independently allocates one excess frame AND sample.
        for rate, total in [(25, 51), (48000, 96001)]:
            self.assertEqual(
                sum(tick(c.end - c.begin, f"1/{rate}") for c in self.clips), total
            )

    def test_independent_zero_hides_drift(self):
        frames, samples = assemble(
            self.work, "wrong", self.files["export"], self.clips, independent=True
        )
        self.assertEqual(len(frames), 50)
        self.assertEqual(len(samples), 96000)
        self.assertEqual(frames[26:], [("b", n) for n in range(1, 25)])
        self.assertNotEqual(samples[0], 0)
        np.testing.assert_array_equal(samples[:48785], signal("a")[816:49601])

    def test_joint_concat_inserts_silence(self):
        output = self.work / "joint.mov"
        render_master(output, self.files["export"], self.clips, joint=True)
        result = validate(output, self.clips[-1].stop)
        self.assertEqual(result["code"], "TIMELINE_MISMATCH")
        self.assertEqual(result["decoded"], [50, 97135])
        pcm = audio_samples(output)
        self.assertFalse(pcm[48785:49920].any())
        np.testing.assert_array_equal(pcm[49920:], signal("b")[785:48000])
        (self.work / "joint.json").write_text(json.dumps(result), encoding="utf8")

    def test_unrepresentable(self):
        a, b = map(Clock.read, self.files["export"])
        off_grid = replace(a, pts=(a.pts[0], a.pts[1] + 1, *a.pts[2:]))
        for clock, clip, reason in [
            (a, Clip("gap", "a", 121000, 199000), "NO_FRAME"),
            (a, Clip("tail", "a", 17000, 1046000), "FRAME_BUDGET"),
            (b, Clip("phase", "b", 0, 950001, 1016335), "SAMPLE_BUDGET"),
            (b, Clip("fraction", "b", 0, 1000000, 1016335), "SAMPLE_PHASE"),
            (a, Clip("silent", "a", 0, 100000), "UNSUPPORTED_AUDIO_GAP"),
            (off_grid, self.clips[0], "UNREPRESENTABLE_PTS"),
        ]:
            with (
                self.subTest(reason=reason),
                self.assertRaisesRegex(ValueError, reason),
            ):
                plan(clock, clip)


if __name__ == "__main__":
    unittest.main()
