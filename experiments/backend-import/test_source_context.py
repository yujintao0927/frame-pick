"""Offline E01 evidence only. No original bytes or permissions are issued by locate()."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
from uuid import uuid4

from fastapi.testclient import TestClient
import psycopg
from psycopg.rows import dict_row
import pytest

import projects
from processing import Refused, verified
from service import connect, digest, verification_receipt
from temporary import database, HERE
from test_e01 import post
import trial
import worker


def import_source(client, source, info, data):
    body = dict(sourceId=source, bytes=len(data), sha256=info["digestRef"])
    opened = post(client, "/uploads", body, source)
    assert opened.status_code == 201
    size = opened.json()["partSize"]
    path = "/uploads/" + opened.json()["uploadId"]
    parts = []
    for n, start in enumerate(range(0, len(data), size), 1):
        chunk = data[start:start + size]
        part = client.put(projects.P + path + f"/parts/{n}", content=chunk,
                          headers={"X-Part-SHA256": digest(chunk)})
        assert part.status_code == 200
        parts.append(dict(n=n, sha256=part.json()["sha256"]))
    queued = post(client, path + "/complete", dict(parts=parts, sha256=digest(data)), "end-" + source)
    assert queued.status_code == 202
    ticket = worker.claim()
    assert ticket[0] == queued.json()["jobId"]
    original = worker.assemble(ticket)
    assert original == data
    assert worker.finish(ticket, worker.probe(original, False))
    worker.verify_next()
    job = client.get(projects.P + "/jobs/" + ticket[0]).json()
    assert job["state"] == "succeeded"
    asset = job["assetId"]
    assert verified(asset, client.get(projects.P + "/assets/" + asset + "/verification").json())
    return asset


def ledger(db):
    return (db.execute("SELECT * FROM revisions ORDER BY id").fetchall(),
            db.execute("SELECT * FROM jobs ORDER BY id").fetchall(),
            db.execute("SELECT count(*) FROM exports").fetchone(),
            db.execute("SELECT count(*) FROM processing").fetchone())


@contextmanager
def isolated_import():
    """One disposable cluster per run. Only the captured test DSN accepts committed faults."""
    if not __debug__:
        raise RuntimeError("Run the offline checks with assertions enabled")
    if not os.getenv("FP_E01_SOURCES"):
        pytest.skip("requires local synthetic E01 MOVs")
    import serve
    folder = Path(os.environ["FP_E01_SOURCES"])
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    inputs = trial.contracts()
    e01, history = inputs["e01"], inputs["history"]
    assert manifest["id"] == "E01" and manifest["inputDigest"] == e01["decision"]["metadata"]["inputDigest"]
    sources = manifest["sources"]
    assert set(sources) == set("abcdefghij")
    token = secrets.token_hex(24)
    with database() as dsn, pytest.MonkeyPatch.context() as patch:
        patch.setenv("FP_EXPERIMENT_DB", dsn)
        # Starlette stores dynamic attributes in this mapping. Restore any outer fixture.
        patch.setitem(serve.app.state._state, "manifest", sources)
        with connect() as db:
            db.execute((HERE / "e01.sql").read_text(encoding="utf8"))
            db.execute("INSERT INTO sessions VALUES (%s,'alice')", (digest(token.encode()),))
        assets = {}
        with TestClient(serve.app, headers={"Authorization": "Bearer " + token}) as client:
            for key in "jgcaifdbhe":
                info = sources[key]
                assert info["ref"] == key + ".mov" and info["durationUs"] == 2_000_000
                data = (folder / info["ref"]).read_bytes()
                assert digest(data) == info["digestRef"]
                info["size"] = len(data)
                assets[key] = import_source(client, key, info, data)
            assert len(set(assets.values())) == 10
            assert post(client, "/generate", {}, "generate").json() == e01["project"]
            assert post(client, "/edits", e01["edit"], "cut").json() == e01["receipt"]
            for key in ("save", "undo"):
                assert post(client, "/edits", history[key], key).json() == history[key + "Receipt"]
            assert client.get(projects.P).json() == history["r4"]
        with connect() as db:
            before = ledger(db)
            assert [r[0] for r in before[0]] == ["r1", "r2", "r3", "r4"]
            assert len(before[1]) == 10 and before[2:] == ((0,), (0,))

        def change(action):
            statements = {
                "revoke-j": "UPDATE sources SET can_read=false WHERE source='j' AND can_read",
                "renew-j": ("UPDATE sources SET can_read=true,version=version+1 "
                            "WHERE source='j' AND NOT can_read"),
                "reverify-a": ("UPDATE assets SET epoch=epoch+1 WHERE upload="
                               "(SELECT upload FROM sources WHERE source='a')"),
            }
            with psycopg.connect(dsn) as writer:
                assert writer.execute(statements[action]).rowcount == 1

        yield assets, inputs, change
        with connect() as db:
            assert ledger(db) == before


@pytest.fixture(scope="module")
def imported():
    with isolated_import() as (assets, inputs, _):
        yield assets, inputs


def locate(db, revision, source, asset, instance, span=None):
    """Inspect a fixed snapshot and current metadata together. Never return a media handle."""
    with db.cursor(row_factory=dict_row) as cur:
        row = cur.execute("""
            SELECT r.snapshot,r.refs,s.can_read,s.can_render,s.version,s.duration,s.expected,
                   u.id AS upload,u.digest,a.id,a.epoch,a.verification,a.error,
                   a.error IS NOT NULL AS has_error
            FROM revisions r CROSS JOIN sources s JOIN uploads u ON u.id=s.upload
            JOIN assets a ON a.upload=u.id
            WHERE r.id=%s AND s.source=%s AND u.owner='alice' AND u.project=%s AND u.state='ready'
        """, (revision, source, projects.PROJECT)).fetchone()
    if not row or row["snapshot"]["revision"] != revision or not row["can_read"]:
        raise Refused("ACCESS")
    clips = [c for c in row["snapshot"]["clips"] if c["id"] == instance]
    ref = row["refs"].get(source)
    if (len(clips) != 1 or clips[0]["assetId"] != source or not ref
            or ref["sourceId"] != source or ref["assetId"] != asset or row["id"] != asset):
        raise Refused("BINDING")
    if not verified(asset, verification_receipt(asset, row["verification"], row["error"], row["has_error"])):
        raise Refused("UNVERIFIED")
    if (ref["permissionVersion"] != row["version"] or ref["verificationEpoch"] != row["epoch"]
            or ref["durationUs"] != row["duration"]
            or not ref["digestRef"] == row["digest"] == row["expected"]):
        raise Refused("SOURCE_CHANGED")
    clip = clips[0]
    begin, end = (clip["inUs"], clip["outUs"]) if span is None else span
    if not (type(begin) is type(end) is int and 0 <= begin < end <= row["duration"]):
        raise Refused("RANGE")
    if begin < clip["inUs"] or end > clip["outUs"]:
        return "source-only"
    # Same repeatable-read snapshot. Never fetch bytes for unselected or removed spans.
    actual, = db.execute("SELECT encode(sha256(original),'hex') FROM uploads WHERE id=%s",
                         (row["upload"],)).fetchone()
    if actual != row["digest"]:
        raise Refused("SOURCE_CHANGED")
    offset = clip["startUs"] - clip["inUs"]
    return begin + offset, end + offset


def test_fixed_instances(imported):
    assets, inputs = imported
    captions = inputs["captions"]
    cv, = [w for w in captions["words"] if w["transcriptRef"] == "mock-a" and w["id"] == "cv"]
    sent, = [w for w in captions["words"] if w["transcriptRef"] == "mock-a" and w["id"] == "sent"]
    cross, = [w for w in captions["cross"]["words"] if w["transcriptRef"] == "mock-a-cross"
              and w["id"] == "sent"]
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        for rev, snapshot, refs in db.execute("SELECT id,snapshot,refs FROM revisions ORDER BY id"):
            assert snapshot == trial._expected_snapshot(inputs, rev)
            assert set(refs) == set("ajgdhi")
            for key, ref in refs.items():
                assert ref["assetId"] == assets[key]
                assert ref["permissionVersion"] == ref["verificationEpoch"] == 1
            anchor = (db, rev, "a", assets["a"], "a")
            cut = 0 if rev == "r1" else 1_000_000
            assert locate(*anchor) == (0, 2_000_000 - cut)
            assert locate(*anchor, (cv["begin"], cv["end"])) == (1_000_000 - cut, 1_400_000 - cut)
            for span in ((0, 1_000_000), (800_000, 1_200_000),
                         (sent["begin"], sent["end"]), (cross["begin"], cross["end"])):
                assert locate(*anchor, span) == ("source-only" if cut else span)
            for key, start in (("j", 2_000_000), ("g", 4_000_000)):
                assert locate(db, rev, key, assets[key], key) == (start - cut, start + 2_000_000 - cut)
        assert db.execute("SELECT can_read,can_render FROM sources WHERE source='f'").fetchone() == (True, True)
        for key, asset, instance in (("f", "f", "f"), ("a", "j", "a"), ("a", "a", "j")):
            with pytest.raises(Refused, match="^BINDING$"):
                locate(db, "r2", key, assets[asset], instance)
        with pytest.raises(Refused, match="^ACCESS$"):
            locate(db, "r99", "a", assets["a"], "a")
        for span in ((0, 0), (False, 10), (-1, 1), (0, 2_000_001)):
            with pytest.raises(Refused, match="^RANGE$"):
                locate(db, "r2", "a", assets["a"], "a", span)


def test_versioned_location(imported):
    assets, _ = imported
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        span = (1_200_000, 1_600_000)
        locations = {rev: (rev, locate(db, rev, "a", assets["a"], "a", span))
                     for rev in ("r1", "r2", "r4")}
        assert locations["r1"] == ("r1", span)
        assert locations["r2"] == ("r2", (200_000, 600_000))
        def recheck(selected, cached):
            revision, projection = cached
            if revision != selected or projection != locate(db, selected, "a", assets["a"], "a", span):
                raise Refused("STALE_LOCATION")

        recheck("r2", locations["r2"])
        assert locations["r2"][1] == locations["r4"][1]
        for cached in (locations["r1"], ("r2", locations["r1"][1]), locations["r4"]):
            with pytest.raises(Refused, match="^STALE_LOCATION$"):
                recheck("r2", cached)


def project_span(db, assets, begin, end):
    if type(begin) is not int or type(end) is not int or not 0 <= begin < end:
        raise Refused("RANGE")
    snapshot, = db.execute("SELECT snapshot FROM revisions WHERE id='r2'").fetchone()
    pieces = []
    for clip in snapshot["clips"]:
        start = clip["startUs"]
        offset = clip["inUs"] - start
        left, right = max(begin, start), min(end, clip["outUs"] - offset)
        if left < right:
            key = clip["assetId"]
            pieces.append(locate(db, "r2", key, assets[key], clip["id"],
                                 (left + offset, right + offset)))
    if sum(right - left for left, right in pieces) != end - begin:
        raise Refused("RANGE")
    return pieces


def fresh_span(assets, begin, end):
    """Re-evaluate every covered instance in a new snapshot, including on cache hits."""
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        return project_span(db, assets, begin, end)


@pytest.mark.parametrize("revoked", ["a", "j"])
def test_r2_join_coverage(imported, revoked):
    assets, _ = imported
    with connect() as db, db.transaction(force_rollback=True):
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        assert db.execute("UPDATE sources SET can_read=false WHERE source=%s", (revoked,)).rowcount == 1
        side = (1_000_000, 1_200_000) if revoked == "a" else (800_000, 1_000_000)
        assert project_span(db, assets, *side) == [side]
        with pytest.raises(Refused, match="^ACCESS$"):
            project_span(db, assets, 800_000, 1_200_000)


def decode_seam(assets, seam, expected):
    for source in ("a", "j"):
        with connect() as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            assert project_span(db, assets, *seam) == expected
            original, = db.execute("""
                SELECT u.original FROM uploads u JOIN sources s ON s.upload=u.id
                WHERE s.source=%s AND s.can_read
            """, (source,)).fetchone()
        # The existing verifier decodes synthetic MOVs to a null sink, never a playback file.
        assert worker.probe(original, False, full=True) is None
        del original


def test_post_decode_recheck():
    left, right = (800_000, 1_000_000), (1_000_000, 1_200_000)
    seam = (left[0], right[1])
    expected = [left, right]
    # Dedicated cluster: committed changes cannot leak into other tests.
    with isolated_import() as (assets, _, change), connect() as old:
        old.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        assert project_span(old, assets, *seam) == expected
        decode_seam(assets, seam, expected)
        delivered = []

        def deliver():
            pieces = fresh_span(assets, *seam)
            assert pieces == expected
            delivered.append(pieces)

        deliver()
        assert delivered == [expected]

        def reject_delivery(reason):
            # The original transaction still sees the preflight grant after the writer commits.
            assert project_span(old, assets, *seam) == expected
            with pytest.raises(Refused, match="^" + reason + "$"):
                deliver()
            assert delivered == [expected]

        change("revoke-j")
        reject_delivery("ACCESS")
        assert fresh_span(assets, *left) == [left]
        with pytest.raises(Refused, match="^ACCESS$"):
            fresh_span(assets, *right)

        change("renew-j")
        reject_delivery("SOURCE_CHANGED")
        assert fresh_span(assets, *left) == [left]
        with pytest.raises(Refused, match="^SOURCE_CHANGED$"):
            fresh_span(assets, *right)

        change("reverify-a")
        reject_delivery("SOURCE_CHANGED")
        for side in (left, right):
            with pytest.raises(Refused, match="^SOURCE_CHANGED$"):
                fresh_span(assets, *side)


@pytest.mark.parametrize("change,local_error,render_error", [
    ("UPDATE sources SET can_read=false WHERE source='a'", "ACCESS", "SOURCE_NOT_AVAILABLE"),
    ("UPDATE sources SET can_render=false WHERE source='a'", None, "SOURCE_NOT_AVAILABLE"),
    ("UPDATE sources SET version=version+1 WHERE source='a'", "SOURCE_CHANGED", "SOURCE_CHANGED"),
    ("UPDATE assets SET epoch=epoch+1 WHERE id=%s", "SOURCE_CHANGED", "SOURCE_CHANGED"),
    ("UPDATE assets SET verification='failed' WHERE id=%s", "UNVERIFIED", "UNVERIFIED"),
    ("UPDATE uploads SET owner='bob' WHERE id=(SELECT upload FROM sources WHERE source='a')",
     "ACCESS", "SOURCE_NOT_AVAILABLE"),
    ("UPDATE uploads SET original='bad' WHERE id=(SELECT upload FROM sources WHERE source='a')",
     "SOURCE_CHANGED", "DIGEST_MISMATCH"),
])
def test_single_source_fault(imported, change, local_error, render_error):
    assets, _ = imported
    with connect() as db, db.transaction(force_rollback=True):
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        assert db.execute(change, (assets["a"],) if "%s" in change else ()).rowcount == 1
        for rev in ("r1", "r2"):
            refs, = db.execute("SELECT refs FROM revisions WHERE id=%s", (rev,)).fetchone()
            # Existing full render gate requires all six. A separate instance is still locatable.
            with pytest.raises(Refused, match="^" + render_error + "$"):
                projects.check_refs(db, refs)
            assert locate(db, rev, "g", assets["g"], "g") == (
                (4_000_000, 6_000_000) if rev == "r1" else (3_000_000, 5_000_000))
            anchor = (db, rev, "a", assets["a"], "a")
            if local_error:
                with pytest.raises(Refused, match="^" + local_error + "$"):
                    locate(*anchor, (1_000_000, 2_000_000))
                if local_error == "ACCESS":
                    with pytest.raises(Refused, match="^ACCESS$"):
                        locate(*anchor, (0, 1_000_000))
            else:
                # can_read remains true. A coordinate alone grants no access to the MOV.
                assert locate(*anchor, (1_000_000, 2_000_000)) == (
                    (1_000_000, 2_000_000) if rev == "r1" else (0, 1_000_000))


def test_same_bytes_different_asset(imported):
    assets, _ = imported
    with connect() as db, db.transaction(force_rollback=True):
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        refs, = db.execute("SELECT refs FROM revisions WHERE id='r2'").fetchone()
        original = projects.check_refs(db, refs)["a"]
        replacement = uuid4().hex
        assert db.execute("UPDATE assets SET id=%s WHERE id=%s", (replacement, assets["a"])).rowcount == 1
        current, data = projects.sources(db, ["a"])
        assert data["a"] == original and current["a"] == dict(refs["a"], assetId=replacement)
        with pytest.raises(Refused, match="^SOURCE_CHANGED$"):
            projects.check_refs(db, refs)
        for asset in (assets["a"], replacement):
            with pytest.raises(Refused, match="^BINDING$"):
                locate(db, "r2", "a", asset, "a")
