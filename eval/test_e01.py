import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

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


def t08_evidence(root):
    specs = [
        ("baseline", "r1", "succeeded", None, 200, True),
        ("partial", "r1", "failed", "DIGEST_MISMATCH", 404, False),
        ("render_failed", "r1", "failed", "MEDIA_FAILED", 404, False),
        ("exit", "r1", "failed", "MISSING_OR_WRONG_RESULT", 404, False),
        ("exit_after_result", "r1", "failed", "MEDIA_FAILED", 404, False),
        ("failed", "r1", "failed", "MEDIA_FAILED", 404, False),
        ("short", "r1", "failed", "INVALID_VERIFICATION", 404, False),
        ("copy_failure", "r1", "succeeded", None, 200, False),
        ("cut", "r2", "succeeded", None, 200, True),
    ]
    labels = dict(baseline="r1", copy_failure="retry", cut="r2")
    blobs = dict(r1=b"r1-bytes", retry=b"r1-bytes", r2=b"r2-bytes")
    digests = {label: hashlib.sha256(data).hexdigest() for label, data in blobs.items()}
    rows = ["revision,job_id,epoch,state,registered,hashes,receipts"]
    events, success = [], {}
    for i, (case, rev, state, code, status, local) in enumerate(specs, 1):
        job = f"export-{i:032x}"
        snapshot = dict(jobId=job, baseRevision=rev, revision=rev, seq=4,
                        state=state, stage="verify")
        if state == "succeeded":
            label = labels[case]
            snapshot.update(artifactId=job, sha256=digests[label])
            event = dict(case=case, jobId=job, revision=rev, epoch=1, state=state,
                         code=None, registered=1, hashes=1, receipts=1, snapshot=snapshot,
                         downloadStatus=status, localCopy=local, sha256=digests[label],
                         **{"X-Revision": rev})
            success[case] = (job, label, digests[label], rev, snapshot)
        else:
            snapshot["error"] = dict(code=code, message=code, retryable=False, requestId=job)
            event = dict(case=case, jobId=job, revision=rev, epoch=1, state=state,
                         code=code, registered=0, hashes=0, receipts=0, snapshot=snapshot,
                         downloadStatus=status, localCopy=local)
        events.append(event)
        flag = "1" if state == "succeeded" else "0"
        rows.append(f"{rev},{job},1,{state},{flag},{flag},{flag}")
    (root / "counts.csv").write_text("\n".join(rows) + "\n", encoding="utf8")
    retry_job = success["copy_failure"][0]
    record = dict(tasks=9, previousBefore=digests["r1"], previousAfter=digests["r1"],
                  warning=f"RECEIPT_COPY_FAILED jobId={retry_job} epoch=1 "
                          f"state=succeeded errno=2", events=events)
    (root / "t08.json").write_text(json.dumps(record), encoding="utf8")
    for case, (job, label, digest, rev, snapshot) in success.items():
        (root / (label + ".mp4")).write_bytes(blobs[label])
        (root / (label + ".json")).write_text(
            json.dumps(dict(job=snapshot, project=fixture(rev))), encoding="utf8")
        (root / (label + "-receipt.json")).write_text(json.dumps(dict(
            jobId=job, revision=rev, epoch=1, sha256=digest, planId="plan-" + case)),
            encoding="utf8")
    return root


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

    def test_t08_nine_task_registration_counts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = t08_evidence(Path(temp))
            result = qc.t08(root)
            self.assertEqual((result["tasks"], result["failed"], result["succeeded"]),
                             (9, 6, 3))
            self.assertEqual((result["registered"], result["hashes"], result["receipts"]),
                             (3, 3, 3))
            self.assertEqual(set(result["cases"]), {
                "baseline", "partial", "render_failed", "exit", "exit_after_result",
                "failed", "short", "copy_failure", "cut"})

        def rewrite(name, change):
            def apply(root):
                path = root / name
                data = json.loads(path.read_text(encoding="utf8"))
                change(data)
                path.write_text(json.dumps(data), encoding="utf8")
            return apply

        def edit_counts(change):
            def apply(root):
                path = root / "counts.csv"
                lines = path.read_text(encoding="utf8").splitlines()
                lines[1:] = change(lines[1:])
                path.write_text("\n".join(lines) + "\n", encoding="utf8")
            return apply

        def change_failed(rows):
            for i, row in enumerate(rows):
                if ",failed," in row:
                    rows[i] = row.replace("failed,0,0,0", "failed,1,0,0")
                    break
            return rows

        cases = [
            ("missing task", edit_counts(lambda rows: rows[:-1]), "task count"),
            ("failed registration", edit_counts(change_failed), "registration counts"),
            ("summary count", rewrite("t08.json", lambda d: d.update(tasks=8)),
             "evidence task count"),
            ("copy local flag",
             rewrite("t08.json", lambda d: next(e for e in d["events"]
                                                if e["case"] == "copy_failure"
                                                ).update(localCopy=True)), "event outcome"),
            ("warning fields",
             rewrite("t08.json", lambda d: d.update(warning="RECEIPT_COPY_FAILED")),
             "copy warning"),
            ("download bytes", lambda root: (root / "retry.mp4").write_bytes(b"changed"),
             "download digest"),
            ("job record", rewrite("r1.json", lambda d: d["job"].update(state="failed")),
             "job record"),
            ("receipt binding",
             rewrite("retry-receipt.json", lambda d: d.update(sha256="0" * 64)),
             "receipt binding"),
            ("reused plan",
             rewrite("retry-receipt.json",
                     lambda d: d.update(planId="plan-baseline")), "distinct plans"),
        ]
        for name, change, message in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                root = t08_evidence(Path(temp))
                change(root)
                with self.assertRaisesRegex(ValueError, message):
                    qc.t08(root)
