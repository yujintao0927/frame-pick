import copy
import unittest

import e01_check as qc


def fixture(rev):
    start = 0
    clips = []
    for key in "ajgdhi":
        begin = 1000000 if key == "a" and rev == "r2" else 0
        clips.append(dict(id=key, assetId=key, inUs=begin, outUs=2000000, startUs=start))
        start += 2000000 - begin
    return dict(projectId="synthetic-E01", revision=rev, clips=clips, timeUnit="us",
                schemaVersion=1, overlays=[])


class E01Tests(unittest.TestCase):
    def test_original_and_trim(self):
        for rev, frames, samples in [("r1", 300, 576000), ("r2", 275, 528000)]:
            qc.project(fixture(rev), rev)
            self.assertEqual(len(qc.expected(rev)), frames)
            self.assertEqual(qc.expected(rev)[-1], ("i", 49))
            self.assertEqual(qc.expected(rev)[0], ("a", 300 - frames))
            qc.counts(rev, frames, samples, samples * 1000000 // 48000)

    def test_wrong_order_or_missing(self):
        for order in ("ajgdh", "ajdghi", "ajfdhi"):
            p = fixture("r1")
            p["clips"] = [dict(c, id=s, assetId=s) for c, s in zip(p["clips"], order)]
            with self.assertRaisesRegex(ValueError, "order"):
                qc.project(p, "r1")

    def test_stale_revision_and_wrong_cut(self):
        with self.assertRaisesRegex(ValueError, "revision"):
            qc.project(fixture("r1"), "r2")
        p = fixture("r2")
        p["clips"][0].update(inUs=0, outUs=1000000)
        with self.assertRaisesRegex(ValueError, "interval"):
            qc.project(p, "r2")
        for totals in [(300, 576000, 12000000), (275, 527999, 11000000), (274, 528000, 11000000)]:
            with self.assertRaises(ValueError):
                qc.counts("r2", *totals)

    def test_wrong_media(self):
        frames = qc.expected("r1")
        frames[150:200] = frames[100:150]
        with self.assertRaisesRegex(ValueError, "frame 150"):
            qc.compare_frames("r1", frames)

    def test_download_binding(self):
        job = dict(jobId="one", artifactId="one", revision="r2", baseRevision="r2",
                   state="succeeded", stage="verify", sha256="a" * 64)
        qc.download(job, "r2", "a" * 64)
        for field, bad in [("revision", "r1"), ("baseRevision", "r1"), ("artifactId", "other"),
                           ("sha256", "b" * 64), ("stage", "render"), ("state", "failed")]:
            with self.assertRaises(ValueError):
                qc.download(job | {field: bad}, "r2", "a" * 64)

    def test_recovery_rejects_stale_evidence(self):
        record = dict(jobId="export-recovery",
                      interrupted=dict(state="running", epoch=1, seq=2),
                      recovered=dict(state="succeeded", epoch=2, seq=5, digest="a" * 64))
        evidence = dict(jobId=record["jobId"], epoch=2, sha256="a" * 64)
        measured = dict(digestRef="a" * 64)
        qc.takeover(record, evidence, measured)
        for part, changes in [
            ("interrupted", {"epoch": True}), ("interrupted", {"seq": 3}),
            ("recovered", {"epoch": 1}), ("recovered", {"seq": 5.0}),
            ("recovered", {"state": "cancelled"}), ("recovered", {"digest": "b" * 64}),
        ]:
            with self.subTest(part=part, changes=changes), self.assertRaises(ValueError):
                qc.takeover(record | {part: record[part] | changes}, evidence, measured)
        for changes in ({"jobId": "another"}, {"epoch": 1}, {"sha256": "b" * 64}):
            with self.assertRaises(ValueError):
                qc.takeover(record, evidence | changes, measured)

    def test_browser_stale(self):
        view = dict(before=fixture("r1"), after=fixture("r2"),
                    uploads={k: ["验证通过"] for k in "abcdefghij"},
                    stale=dict(current="r2", received="r1", accepted=False),
                    artifacts=[dict(revision=r, jobId=r, artifactId=r) for r in ("r1", "r2")],
                    edit={"baseRevision": "r1"}, receipt={"revision": "r2"})
        contract = {k: view[k] for k in ("edit", "receipt")}
        qc.browser(view, contract)
        view["stale"]["accepted"] = True
        with self.assertRaisesRegex(ValueError, "stale"):
            qc.browser(view, contract)

    def test_registration(self):
        frozen = [dict(assetId="db-" + s, permissionVersion=2, verificationEpoch=1)
                  for s in "ajgdhi"]
        current = [dict(row, canRead=True, canRender=True, verification=dict(
            assetId=row["assetId"], stage="verify", state="succeeded", usable=True)) for row in frozen]
        qc.registration(frozen, current[::-1], 1)
        for field, value in [("canRead", False), ("canRender", False), ("verification", {}),
                             ("verificationEpoch", 2), ("permissionVersion", 3), ("assetId", "db-x")]:
            for pos in range(6):
                changed = copy.deepcopy(current)
                changed[pos][field] = value
                with self.assertRaisesRegex(ValueError, "unsafe_registration"):
                    qc.registration(frozen, changed, 1)
                qc.registration(frozen, changed, 0)
        with self.assertRaises(ValueError):
            qc.registration(frozen, current[:-1], 1)
        with self.assertRaises(ValueError):
            qc.registration(frozen, current, 0)
