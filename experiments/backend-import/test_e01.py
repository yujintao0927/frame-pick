"""Adversarial changes after successful render, before registration."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
import time
import os
from pathlib import Path
import sys

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
import pytest

import projects
from service import connect, digest
from temporary import HERE, database


@pytest.fixture(scope="module")
def cluster():
    with database() as dsn:
        yield dsn


@pytest.fixture
def prepared(cluster, monkeypatch):
    monkeypatch.setenv("FP_EXPERIMENT_DB", cluster)
    with connect() as db:
        db.execute("DROP TABLE IF EXISTS exports,revisions,sources")
        db.execute("TRUNCATE uploads,parts,jobs,assets,permission,processing")
        db.execute((HERE / "e01.sql").read_text())
        clips = []
        for i, key in enumerate("ajgdhi"):
            data = key.encode()
            db.execute("INSERT INTO uploads VALUES (%s,'alice','synthetic-E01',%s,%s,"
                       "'ready',NULL,%s)", (key,len(data),digest(data),data))
            db.execute("INSERT INTO sources(source,upload,expected,duration) VALUES (%s,%s,%s,2000000)",
                       (key,key,digest(data)))
            db.execute("INSERT INTO assets(id,upload,verification,epoch) "
                       "VALUES (%s,%s,'succeeded',2)", ("db-"+key,key))
            clips.append(dict(id=key,assetId=key,inUs=0,outUs=2000000,startUs=i*2000000))
        refs, _ = projects.sources(db, list("ajgdhi"))
        plan = dict(revision="r1", clips=clips)
        db.execute("INSERT INTO revisions(id,snapshot,refs) VALUES ('r1',%s,%s)",
                   (Jsonb(plan),Jsonb(refs)))
        db.execute("INSERT INTO exports(id,revision,plan,request_key,request,snapshot,refs) "
                   "SELECT 'job','r1','plan','test','{}',snapshot,refs FROM revisions")


CHANGES = {
    "revoke": "UPDATE sources SET can_render=false WHERE source='d'",
    "read": "UPDATE sources SET can_read=false WHERE source='i'",
    "renew": "UPDATE sources SET version=version+1 WHERE source='g'",
    "failed": "UPDATE assets SET verification='failed' WHERE id='db-j'",
    "reverified": "UPDATE assets SET epoch=epoch+1 WHERE id='db-a'",
    "digest": "UPDATE uploads SET original='other' WHERE id='h'",
    "owner": "UPDATE uploads SET owner='bob' WHERE id='i'",
    "plan": "UPDATE exports SET plan='other'",
    "revision": "UPDATE revisions SET snapshot='{}'",
    "expired": "UPDATE exports SET deadline=clock_timestamp()-interval '1 second'",
    "late": "UPDATE exports SET epoch=epoch+1, state='failed',code='NEW_ATTEMPT'",
}


@pytest.mark.parametrize("fault", CHANGES)
def test_registration(prepared, monkeypatch, fault):
    called = []
    def render(job, command, epoch, revision, plan, entries, duration, recheck, cap):
        assert [item["assetId"] for item,_ in entries] == ["db-"+k for k in "ajgdhi"]
        recheck()
        with connect() as db:
            assert db.execute(CHANGES[fault]).rowcount == 1
        called.append(fault)
        return b"output", digest(b"output"), {}, {}

    monkeypatch.setattr(projects, "render_verified", render)
    projects.run_export([])
    assert called == [fault]
    with connect() as db:
        state, code, count = db.execute(
            "SELECT state,code,(SELECT count(*) FROM exports WHERE result IS NOT NULL "
            "OR evidence IS NOT NULL OR digest IS NOT NULL) FROM exports").fetchone()
        assert count == 0 and state != "succeeded"
        if fault == "late":
            assert code == "NEW_ATTEMPT"
        print(json.dumps(dict(fault=fault, registered=count, state=state, code=code)))


def test_revoke_before_verify(prepared, monkeypatch):
    def render(job, command, epoch, revision, plan, entries, duration, recheck, cap):
        with connect() as db:
            db.execute(CHANGES["revoke"])
        recheck()
        pytest.fail("verify must not start")
    monkeypatch.setattr(projects, "render_verified", render)
    projects.run_export([])
    with connect() as db:
        assert db.execute("SELECT state,result FROM exports").fetchone() == ("failed",None)


def test_reject_before_render(prepared, monkeypatch):
    with connect() as db:
        db.execute(CHANGES["failed"])
    monkeypatch.setattr(projects, "render_verified", lambda *a, **k: pytest.fail("render started"))
    projects.run_export([])
    with connect() as db:
        assert db.execute("SELECT state,result FROM exports").fetchone() == ("failed",None)


def load_media():
    folder = Path(os.environ["FP_E01_SOURCES"])
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    with connect() as db:
        for key in "ajgdhi":
            item = manifest["sources"][key]
            data = (folder / (key+".mov")).read_bytes()
            checksum = digest(data)
            assert item["assetId"] == key and checksum == item["digestRef"]
            db.execute("UPDATE uploads SET original=%s,size=%s,digest=%s WHERE id=%s",
                       (data,len(data),checksum,key))
            db.execute("UPDATE sources SET expected=%s WHERE source=%s", (checksum,key))
        refs, _ = projects.sources(db, list("ajgdhi"))
        db.execute("UPDATE revisions SET refs=%s", (Jsonb(refs),))
        db.execute("UPDATE exports SET refs=%s", (Jsonb(refs),))


if os.getenv("FP_E01_SOURCES") and os.getenv("FP_MEDIA_WORKER"):
    @pytest.mark.parametrize("fault", ["revoke", "failed", "late"])
    def test_real_interleaving(prepared, monkeypatch, fault):
        """Inject after the real JSONL verify has completed, before registration."""
        load_media()
        original = projects.render_verified
        observed = []

        def interleave(*args, **kwargs):
            product = original(*args, **kwargs)
            assert product[3]["frames"] == 300 and product[3]["samples"] == 576000
            with connect() as db:
                assert db.execute(CHANGES[fault]).rowcount == 1
            observed.append(product[1])
            return product

        monkeypatch.setattr(projects, "render_verified", interleave)
        projects.run_export([os.getenv("FP_MEDIA_PYTHON", sys.executable), "-B",
                             str(Path(os.environ["FP_MEDIA_WORKER"]).resolve(strict=True))])
        assert len(observed) == 1
        with connect() as db:
            state, code, count = db.execute(
                "SELECT state,code,(SELECT count(*) FROM exports WHERE result IS NOT NULL "
                "OR evidence IS NOT NULL OR digest IS NOT NULL) FROM exports").fetchone()
            assert count == 0 and state == "failed"
            assert code == {"late":"NEW_ATTEMPT","revoke":"SOURCE_NOT_AVAILABLE",
                            "failed":"UNVERIFIED"}[fault]
            print(json.dumps(dict(fault=fault, rendered=observed[0], registered=count, code=code)))


EDIT = dict(baseRevision="r1", groupId="e01-cut", commands=[dict(
    op="rippleDelete", clipId="a", fromSourceUs=0, toSourceUs=1000000)])
EXPORT = dict(kind="export", baseRevision="r1")


def post(client, route, body, key):
    return client.post(projects.P + route, json=body, headers={"Idempotency-Key": key})


def counts():
    with connect() as db:
        return db.execute("SELECT (SELECT count(*) FROM revisions WHERE id='r2'),"
                          "(SELECT count(*) FROM exports WHERE id<>'job')").fetchone()


@pytest.mark.parametrize("field,value", [
    ("fromSourceUs", False), ("fromSourceUs", 0.0), ("toSourceUs", 1000000.0)])
def test_replay_type(prepared, field, value):
    invalid = dict(EDIT, commands=[{**EDIT["commands"][0], field:value}])
    with TestClient(projects.app) as client:
        assert post(client, "/edits", invalid, "cut").status_code == 422
        original = post(client, "/edits", EDIT, "cut")
        assert original.status_code == 200
        assert post(client, "/edits", invalid, "cut").status_code == 422
        replay = post(client, "/edits", EDIT, "cut")
        assert replay.status_code == 200 and replay.json() == original.json()
        assert counts() == (1,0)


def test_replay_and_refresh(prepared):
    with TestClient(projects.app) as client:
        first = post(client, "/edits", EDIT, "cut")
        assert first.status_code == 200
        other = dict(EDIT, groupId="tab-b")
        changed = post(client, "/edits", other, "cut")
        assert changed.status_code == 409 and changed.json()["code"] == "KEY_CONFLICT"
        stale = post(client, "/edits", other, "tab-b")
        assert stale.status_code == 409 and stale.json()["currentRevision"] == "r2"
        assert stale.json()["code"] == "REVISION_CONFLICT"
        receipt = post(client, "/jobs", EXPORT, "export")
        job = receipt.json()["jobId"]
        with connect() as db:
            db.execute("UPDATE exports SET state='running',stage='verify',seq=3 WHERE id=%s", (job,))
        assert post(client, "/jobs", EXPORT, "export").json() == receipt.json()
        assert post(client, "/jobs", dict(EXPORT, baseRevision="r2"), "export").status_code == 409
        latest = client.get(projects.P + "/jobs/" + job).json()
        assert latest == dict(jobId=job, revision="r1", baseRevision="r1", seq=3,
                              state="running", stage="verify")
        assert counts() == (1,1)


def test_edit_while_export_holds_references(prepared, monkeypatch):
    # Match the architecture reproducer. Observe a real database wait, not a sleep race.
    held = Event()
    check = projects.check_refs

    def pause(db, refs, *args):
        data = check(db, refs, *args)
        if not held.is_set():
            held.set()
            with connect() as observer:
                observer.autocommit = True
                for _ in range(200):
                    if observer.execute("SELECT 1 FROM pg_stat_activity WHERE "
                                        "%s=ANY(pg_blocking_pids(pid))",
                                        (db.info.backend_pid,)).fetchone():
                        break
                    time.sleep(.02)
                else:
                    pytest.fail("expected an edit blocked by the export transaction")
        return data

    monkeypatch.setattr(projects, "check_refs", pause)
    with TestClient(projects.app) as client, ThreadPoolExecutor(2) as pool:
        export = pool.submit(post, client, "/jobs", EXPORT, "export")
        assert held.wait(5)
        edit = pool.submit(post, client, "/edits", EDIT, "cut")
        assert export.result(timeout=10).status_code == 202
        assert edit.result(timeout=10).status_code == 200
        assert counts() == (1,1)


def test_parallel_duplicates(prepared):
    with TestClient(projects.app) as client, ThreadPoolExecutor(4) as pool:
        for path,body,key,status in [("/jobs",EXPORT,"export",202),("/edits",EDIT,"edit",200)]:
            results = list(pool.map(lambda _: post(client,path,body,key), range(4)))
            assert all(r.status_code == status and r.json() == results[0].json() for r in results)
        assert counts() == (1,1)


def test_two_independent_edits(prepared):
    with TestClient(projects.app) as client, ThreadPoolExecutor(2) as pool:
        def submit(key):
            return post(client, "/edits", dict(EDIT, groupId=key), key)
        winner, stale = sorted(pool.map(submit, ["one","two"]), key=lambda r: r.status_code)
        assert winner.status_code == 200 and winner.json()["revision"] == "r2"
        assert stale.status_code == 409 and stale.json()["currentRevision"] == "r2"
        assert counts() == (1,0)


def test_concurrent_registration(prepared, monkeypatch):
    calls = []
    def render(job, command, epoch, revision, plan, entries, duration, recheck, cap):
        calls.append((job,epoch))
        recheck()
        return b"result", digest(b"result"), {}, {}
    monkeypatch.setattr(projects, "render_verified", render)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(projects.run_export, [[],[],[],[]]))
    assert calls == [("job",1)]
    with connect() as db:
        assert db.execute("SELECT state,epoch,result FROM exports").fetchall() == [
            ("succeeded",1,b"result")]


def select_cut():
    with connect() as db:
        snapshot, refs = db.execute("SELECT snapshot,refs FROM revisions WHERE id='r1'").fetchone()
        snapshot["revision"] = "r2"
        snapshot["clips"][0]["inUs"] = 1000000
        for clip in snapshot["clips"][1:]:
            clip["startUs"] -= 1000000
        db.execute("INSERT INTO revisions(id,snapshot,refs) VALUES ('r2',%s,%s)",
                   (Jsonb(snapshot),Jsonb(refs)))
        db.execute("UPDATE exports SET revision='r2',snapshot=%s", (Jsonb(snapshot),))


def reject_before_send(monkeypatch, script):
    select_cut()
    monkeypatch.setattr(projects, "render_verified",
                        lambda *a, **k: pytest.fail("sent a cut to an unconfirmed worker"))
    projects.run_export([sys.executable, "-B", str(script)])
    with connect() as db:
        assert db.execute("SELECT state,code,result FROM exports").fetchone() == (
            "failed", "UNSUPPORTED_ENGINE", None)


def test_unknown_worker(prepared, monkeypatch, tmp_path):
    script = tmp_path / "worker.py"
    script.write_text("# unconfirmed engine", encoding="utf8")
    reject_before_send(monkeypatch, script)


if os.getenv("FP_LEGACY_WORKER"):
    def test_legacy_worker(prepared, monkeypatch):
        script = Path(os.environ["FP_LEGACY_WORKER"])
        assert digest(script.read_bytes().replace(b"\r\n",b"\n")) == (
            "c60f5876e7c1c081611d2f9265a72e3d23ac085f531fca7db600b67c08f29fc3")
        reject_before_send(monkeypatch, script)


if os.getenv("FP_MEDIA_WORKER"):
    def test_changed_dependency(prepared, monkeypatch, tmp_path):
        root = Path(os.environ["FP_MEDIA_WORKER"]).parent
        for name in ("worker.py","streaming.py","run.py","timeline.py"):
            (tmp_path / name).write_bytes((root / name).read_bytes())
        (tmp_path / "timeline.py").write_text("# changed", encoding="utf8")
        reject_before_send(monkeypatch, tmp_path / "worker.py")


if os.getenv("FP_LEGACY_WORKER") and os.getenv("FP_E01_SOURCES"):
    def test_legacy_whole_clips(prepared):
        load_media()
        projects.run_export([os.getenv("FP_MEDIA_PYTHON",sys.executable), "-B",
                             os.environ["FP_LEGACY_WORKER"]])
        with connect() as db:
            state, evidence = db.execute("SELECT state,evidence FROM exports").fetchone()
            assert state == "succeeded"
            assert evidence["renderResult"]["engineVersion"] == "synthetic-1"
            assert evidence["verifyResult"]["frames"] == 300
