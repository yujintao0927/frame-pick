import unittest

import e01_captions as captions


class CaptionChecks(unittest.TestCase):
    def test_media_cannot_swap_transcript_while_retaining_same_pixels(self):
        ref = dict(id="a", clipId="a", transcriptRef="current", wordIds=["one"], displayText="字")
        data = dict(references=[ref], words=[dict(id="one", begin=0, end=40000, transcriptRef="current")])
        project = dict(revision="r1", clips=[dict(id="a", inUs=0, outUs=40000, startUs=0)])
        cue = dict(ref, frames=[0, 1], lines=["字"], transcriptRef="stale")
        measured = dict(observedFrames={"a": [0, 1]})
        media = dict(plan=dict(visible=[cue]), preview=measured, export=measured)
        with self.assertRaisesRegex(ValueError, "media reference"):
            captions.projection(project, data, "regular", media)

    def test_cut_word_cannot_leak_or_delay_next_word(self):
        clip = dict(id="a", startUs=0, inUs=1000000, outUs=2000000)
        words = [dict(id="cut", begin=600000, end=1120000, transcriptRef="t"),
                 dict(id="next", begin=1120000, end=1400000, transcriptRef="t")]
        ref = dict(clipId="a", transcriptRef="t", wordIds=["cut"])
        self.assertIsNone(captions.interval(clip, words, ref))
        self.assertEqual(captions.interval(clip, words, dict(ref, wordIds=["next"])), [3, 10])

    def test_fractional_bounds_and_instance_identity(self):
        clip = dict(id="h", startUs=7000000, inUs=0, outUs=2000000)
        words = [dict(id="first", begin=137000, end=700000, transcriptRef="t"),
                 dict(id="last", begin=700000, end=1917000, transcriptRef="t")]
        ref = dict(clipId="h", transcriptRef="t", wordIds=["first", "last"])
        self.assertEqual(captions.interval(clip, words, ref), [179, 223])
        for change in (dict(clipId="h-copy"), dict(transcriptRef="stale"),
                       dict(wordIds=["last", "first"]), dict(wordIds=["first", "first"])):
            with self.assertRaises(ValueError):
                captions.interval(clip, words, ref | change)

    def test_replay_of_save_cannot_rewind_head(self):
        fixture = dict(save={"baseRevision": "r2"}, saveReceipt={"revision": "r3"})
        step = dict(key="save", body="save", receipt="saveReceipt", head="r4", status=200)
        actual = dict(key="save", body=fixture["save"], response=fixture["saveReceipt"],
                      status=200, head="r4")
        captions.edit(fixture, step, actual)
        for change in (dict(head="r3"), dict(response={"revision": "r4"}),
                       dict(key="other"), dict(status=202), dict(body={"baseRevision": "r4"})):
            with self.assertRaises(ValueError):
                captions.edit(fixture, step, actual | change)

    def test_stale_base_must_include_current_revision(self):
        step = dict(key="new", body="save", head="r3", status=409,
                    code="REVISION_CONFLICT", currentRevision="r3")
        actual = dict(key="new", body={}, response=dict(code="REVISION_CONFLICT"),
                      status=409, head="r3")
        with self.assertRaises(ValueError):
            captions.edit(dict(save={}), step, actual)
