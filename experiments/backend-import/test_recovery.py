"""FP12. Disposable DB only. No network fault controls in the service."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
from threading import Barrier, Event
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

import projects
import serve
from service import connect, digest
from test_e01 import cluster, prepared, seed_export, select_cut, load_media

JOB = "export-recovery"
URL = projects.P + "/jobs/" + JOB


@pytest.fixture
def queued(prepared):
    with connect() as db:
        db.execute("UPDATE exports SET id=%s", (JOB,))


def expire():
    # Advance only the lease under test. Never change the machine clock.
    with connect() as db:
        assert db.execute("UPDATE exports SET deadline=clock_timestamp()-interval '1 second' "
                          "WHERE id=%s AND state='running'", (JOB,)).rowcount == 1


def snapshot():
    with connect() as db:
        return db.execute("SELECT state,epoch,seq,code,result,digest,evidence FROM exports "
                          "WHERE id=%s", (JOB,)).fetchone()


def wait_for(check, seconds=8):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if check():
            return
        time.sleep(.05)
    pytest.fail("timed out waiting for worker state")


def test_cancel_queued(queued):
    with TestClient(projects.app) as client:
        cancelled = client.post(URL+"/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["state"] == "cancelled"
        assert cancelled.json() == client.post(URL+"/cancel").json() == client.get(URL).json()
    projects.run_export([])
    assert snapshot() == ("cancelled",0,2,None,None,None,None)


def test_exhausted(queued, monkeypatch):
    with connect() as db:
        db.execute("UPDATE exports SET epoch=3,state='running',deadline=clock_timestamp()")
    monkeypatch.setattr(projects, "render_verified", lambda *a, **kw: pytest.fail("fourth attempt"))
    projects.run_export([])
    assert snapshot() == ("failed",3,2,"RECOVERY_EXHAUSTED",None,None,None)


if os.getenv("FP_E01_SOURCES") and os.getenv("FP_MEDIA_WORKER"):
    def test_kill_and_recover(monkeypatch, tmp_path):
        """Exercise the launcher's real dispatcher and real render/verify, without a public port."""
        runtime = tmp_path / "isolated"
        # Other tests have already started the shared ASGI app. Isolate the launcher lifecycle.
        monkeypatch.setattr(serve, "app", FastAPI())
        monkeypatch.setattr(sys, "argv", ["serve.py","--runtime",str(runtime)])
        monkeypatch.setattr(serve, "setup_sources", lambda *args: {})
        monkeypatch.setenv("FP_MEDIA_PYTHON", os.getenv("FP_MEDIA_PYTHON", sys.executable))
        for name in ("FP_EXPERIMENT_DB", "FP_RECEIPTS"):
            monkeypatch.delenv(name, raising=False)
        workers = []

        def interrupt(server):
            with connect() as db:
                seed_export(db)
                db.execute("UPDATE exports SET id=%s,state='preparing'", (JOB,))
            load_media()
            select_cut()
            worker = serve.app.state.worker
            workers.append(worker)
            with connect() as blocker:
                blocker.execute("SELECT id FROM revisions WHERE id='r2' FOR UPDATE")
                with connect() as db:
                    db.execute("UPDATE exports SET state='queued'")
                # Claim is committed. The revision lock holds the child before FFmpeg starts.
                wait_for(lambda: snapshot()[:2] == ("running",1))
                worker.kill()
                worker.wait(timeout=10)
            interrupted = snapshot()
            assert interrupted == ("running",1,2,None,None,None,None)
            expire()
            wait_for(lambda: serve.app.state.worker is not worker)
            workers.append(serve.app.state.worker)
            wait_for(lambda: snapshot()[0] in ("succeeded","failed"), 75)
            state, epoch, seq, code, result, checksum, receipt = snapshot()
            assert (state,epoch,seq,code) == ("succeeded",2,5,None)
            assert checksum == digest(result) == receipt["sha256"]
            assert receipt["epoch"] == 2 and receipt["revision"] == "r2"
            report = receipt["verifyResult"]
            assert (report["frames"], report["samples"]) == (275,528000)
            path = runtime / "receipts" / (JOB+".json")
            # The dispatcher writes the local copy after committing the database row.
            def copy_ready():
                if not path.exists():
                    return False
                try:
                    return json.loads(path.read_text(encoding="utf8")) == receipt
                except json.JSONDecodeError:
                    return False

            wait_for(copy_ready)
            if os.getenv("FP_RECOVERY_EVIDENCE"):
                # Synthetic bytes and public receipts only. Never copy the runtime token or DSN.
                out = Path(os.environ["FP_RECOVERY_EVIDENCE"])
                out.mkdir(exist_ok=False)
                (out / "r2.mp4").write_bytes(result)
                (out / "r2-receipt.json").write_text(json.dumps(receipt), encoding="utf8")
                (out / "recovery.json").write_text(json.dumps(dict(
                    jobId=JOB, interrupted=dict(state=interrupted[0],epoch=interrupted[1],
                                               seq=interrupted[2]),
                    recovered=dict(state=state,epoch=epoch,seq=seq,digest=checksum))),
                    encoding="utf8")
            print(json.dumps(dict(jobId=JOB,epoch=epoch,seq=seq,verify=report)),flush=True)

        monkeypatch.setattr(serve.uvicorn.Server, "run", interrupt)
        serve.main()
        assert len(workers) == 2 and all(p.poll() is not None for p in workers)
        assert not runtime.exists()


@pytest.mark.parametrize("case", ["late_success", "late_failure", "revoked", "cancelled"])
def test_compete_for_expired_job(queued, monkeypatch, tmp_path, case):
    old_ready, release = Event(), Event()
    start = Barrier(2, timeout=8)
    calls = []

    def render(job, command, epoch, revision, plan, entries, duration, recheck, cap):
        calls.append(epoch)
        recheck()
        if epoch == 1:
            old_ready.set()
            assert release.wait(15)
            if case == "late_failure":
                raise projects.Refused("LATE_FAILURE")
        data = f"output-{epoch}".encode()
        return data, digest(data), {}, {}

    def compete():
        start.wait()
        projects.run_export([], tmp_path)

    monkeypatch.setattr(projects, "render_verified", render)
    with ThreadPoolExecutor(3) as pool, TestClient(projects.app) as client:
        old = pool.submit(projects.run_export, [], tmp_path)
        try:
            assert old_ready.wait(8)
            assert snapshot()[:3] == ("running",1,3)
            # A healthy lease must not be stolen.
            projects.run_export([], tmp_path)
            assert calls == [1]
            expire()
            if case == "revoked":
                with connect() as db:
                    db.execute("UPDATE sources SET can_render=false WHERE source='d'")
            if case == "cancelled":
                assert client.post(URL+"/cancel").json()["state"] == "cancelled"
            competitors = [pool.submit(compete) for _ in range(2)]
            for future in competitors:
                future.result(timeout=8)
            winner = snapshot()
        finally:
            release.set()
        old.result(timeout=8)
        assert snapshot() == winner
        if case in ("late_success","late_failure"):
            assert calls == [1,2]
            assert winner[:6] == ("succeeded",2,6,None,b"output-2",digest(b"output-2"))
            assert winner[6]["epoch"] == 2
            file, = tmp_path.glob("*.json")
            assert json.loads(file.read_text(encoding="utf8")) == winner[6]
        else:
            assert calls == [1] and not list(tmp_path.iterdir())
            if case == "revoked":
                assert winner == ("failed",2,5,"SOURCE_NOT_AVAILABLE",None,None,None)
            else:
                assert winner == ("cancelled",1,4,None,None,None,None)
        # Repeated cancellation must preserve every terminal state, including success.
        assert client.post(URL+"/cancel").json() == client.get(URL).json()
        assert snapshot() == winner
        print(json.dumps(dict(case=case, state=winner[0], epoch=winner[1], seq=winner[2],
                              rendered=calls, registered=int(winner[4] is not None))))


@pytest.mark.parametrize("first", ["cancel","register"])
def test_cancel_registration_race(queued, monkeypatch, first):
    # Pause the winner while it holds the row lock. Observe the loser actually waiting.
    verified, locked = Event(), Event()
    original_gate = projects.gate
    original_snapshot = projects.export_snapshot

    def pause(db):
        locked.set()
        with connect() as observer:
            observer.autocommit = True
            wait_for(lambda: observer.execute(
                "SELECT 1 FROM pg_stat_activity WHERE %s=ANY(pg_blocking_pids(pid))",
                (db.info.backend_pid,)).fetchone())

    def render(job, command, epoch, revision, plan, entries, duration, recheck, cap):
        recheck()
        verified.set()
        if first == "cancel":
            assert locked.wait(8)
        return b"winner", digest(b"winner"), {}, {}

    def gate(db, job, epoch, previous=None, audit=None):
        row = original_gate(db, job, epoch, previous, audit)
        if audit is not None and first == "register":
            pause(db)
        return row

    def cancel_snapshot(db, job):
        if first == "cancel" and not locked.is_set():
            pause(db)
        return original_snapshot(db, job)

    monkeypatch.setattr(projects, "render_verified", render)
    monkeypatch.setattr(projects, "gate", gate)
    monkeypatch.setattr(projects, "export_snapshot", cancel_snapshot)
    with ThreadPoolExecutor(2) as pool, TestClient(projects.app) as client:
        run = pool.submit(projects.run_export, [])
        assert verified.wait(8)
        if first == "register":
            assert locked.wait(8)
        cancel = pool.submit(client.post, URL+"/cancel")
        run.result(timeout=12)
        response = cancel.result(timeout=12)
        assert response.status_code == 200
        terminal = response.json()
        assert terminal == client.get(URL).json() == client.post(URL+"/cancel").json()
        assert terminal["seq"] == 4
        if first == "cancel":
            assert terminal["state"] == "cancelled" and "artifactId" not in terminal
            assert snapshot()[4:] == (None,None,None)
        else:
            assert terminal["state"] == "succeeded" and terminal["artifactId"] == JOB
            assert snapshot()[4] == b"winner"
        print(json.dumps(dict(first=first, terminal=terminal)))


def test_cancel_and_replay(queued):
    with connect() as db:
        db.execute("DELETE FROM exports")
    with TestClient(projects.app) as client:
        body = dict(kind="export", baseRevision="r1")
        headers = {"Idempotency-Key":"restart"}
        receipt = client.post(projects.P+"/jobs",json=body,headers=headers).json()
        path = projects.P+"/jobs/"+receipt["jobId"]
        cancelled = client.post(path+"/cancel").json()
        assert cancelled["state"] == "cancelled"
        assert client.post(projects.P+"/jobs",json=body,headers=headers).json() == receipt
        assert client.get(path).json() == cancelled
        assert client.post(URL+"/cancel").status_code == 404
        assert client.post(path.replace("synthetic-E01","other")+"/cancel").status_code == 404
        projects.run_export([])
        with connect() as db:
            assert db.execute("SELECT state,epoch,count(*) FROM exports GROUP BY state,epoch").fetchall() == [
                ("cancelled",0,1)]
        fresh = client.post(projects.P+"/jobs",json=body,headers={"Idempotency-Key":"new-export"})
        assert fresh.status_code == 202 and fresh.json()["jobId"] != receipt["jobId"]
        assert fresh.json()["state"] == "queued" and client.get(path).json() == cancelled


def test_lease_expires_while_checking_inputs(queued, monkeypatch):
    original_claim = projects.claim_export
    original_check = projects.check_refs
    checked = Event()

    def short_lease():
        ticket = original_claim()
        with connect() as db:
            db.execute("UPDATE exports SET deadline=clock_timestamp()+interval '1 second'")
        return ticket

    def slow_check(db, refs, audit=None):
        data = original_check(db, refs, audit)
        # Let the committed lease expire. An UPDATE here would roll back with the guard.
        db.execute("SELECT pg_sleep(1.05)")
        checked.set()
        return data

    monkeypatch.setattr(projects, "claim_export", short_lease)
    monkeypatch.setattr(projects, "check_refs", slow_check)
    monkeypatch.setattr(projects, "render_verified", lambda *a, **kw: pytest.fail("stale render"))
    projects.run_export([])
    assert checked.is_set()
    assert snapshot() == ("running",1,2,None,None,None,None)


def test_failure_waits_past_lease(queued, monkeypatch):
    rendering, release = Event(), Event()

    def fail(*args, **kwargs):
        rendering.set()
        assert release.wait(8)
        raise projects.Refused("LATE_FAILURE")

    monkeypatch.setattr(projects, "render_verified", fail)
    with ThreadPoolExecutor(1) as pool:
        worker = pool.submit(projects.run_export, [])
        assert rendering.wait(8)
        with connect() as db:
            db.execute("UPDATE exports SET deadline=clock_timestamp()+interval '1 second'")
        with connect() as blocker, connect() as observer:
            observer.autocommit = True
            blocker.execute("SELECT id FROM exports WHERE id=%s FOR UPDATE", (JOB,))
            release.set()
            wait_for(lambda: observer.execute(
                "SELECT 1 FROM pg_stat_activity WHERE %s=ANY(pg_blocking_pids(pid))",
                (blocker.info.backend_pid,)).fetchone())
            wait_for(lambda: observer.execute(
                "SELECT deadline<=clock_timestamp() FROM exports WHERE id=%s", (JOB,)
            ).fetchone()[0])
        worker.result(timeout=8)
    assert snapshot() == ("running",1,2,None,None,None,None)
    assert projects.claim_export() == (JOB,2)


def test_crashes_stop_at_limit(queued, monkeypatch):
    def crash(*args, **kwargs):
        raise RuntimeError("interrupted")

    monkeypatch.setattr(projects, "render_verified", crash)
    for epoch in (1,2,3):
        with pytest.raises(RuntimeError, match="interrupted"):
            projects.run_export([])
        assert snapshot()[:3] == ("running",epoch,epoch+1)
        expire()
    projects.run_export([])
    projects.run_export([])
    assert snapshot() == ("failed",3,5,"RECOVERY_EXHAUSTED",None,None,None)
