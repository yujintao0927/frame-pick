"""Adversarial changes after successful render, before registration."""
import json
import os
from pathlib import Path
import sys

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


if os.getenv("FP_E01_SOURCES") and os.getenv("FP_MEDIA_WORKER"):
    @pytest.mark.parametrize("fault", ["revoke", "failed", "late"])
    def test_real_interleaving(prepared, monkeypatch, fault):
        """Inject after the real JSONL verify has completed, before registration."""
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
