"""Explicit pytest integration suite. See docs/evaluation/recovery.md."""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient
from psycopg.errors import DeadlockDetected

sys.path.insert(0, str(Path(os.environ["E01_BACKEND"]).resolve()))
import projects
from test_e01 import cluster, prepared  # reuse the backend's disposable DB and six-source fixture


@pytest.fixture
def api(prepared):
    contract = Path(os.environ["E01_CONTRACT"])
    edit = json.loads(contract.read_text(encoding="utf8"))["edit"]
    with projects.connect() as db:
        # Discard only the pre-seeded fake export in this fixture.
        assert db.execute("DELETE FROM exports WHERE id='job'").rowcount == 1
    with TestClient(projects.app) as client:
        def post(path, key, body):
            try:
                response = client.post(projects.P + path, json=body, headers={"Idempotency-Key": key})
                return response.status_code, response.json()
            except DeadlockDetected as error:
                return error.sqlstate, {}
        yield post, edit


def totals():
    with projects.connect() as db:
        return db.execute("""SELECT (SELECT count(*) FROM revisions WHERE id='r2'),
            count(*), count(DISTINCT plan), count(result) FROM exports""").fetchone()


def test_overlap(api, monkeypatch):
    post, edit = api
    held = Event()
    original = projects.check_refs
    waiting = []

    def barrier(db, *args, **kwargs):
        result = original(db, *args, **kwargs)
        if not held.is_set():
            held.set()
            with projects.connect() as observer:
                observer.autocommit = True
                for _ in range(150):
                    row = observer.execute("""SELECT pid FROM pg_stat_activity
                        WHERE %s = ANY(pg_blocking_pids(pid))""", (db.info.backend_pid,)).fetchone()
                    if row:
                        waiting.append(True)
                        break
                    time.sleep(.02)
        return result

    monkeypatch.setattr(projects, "check_refs", barrier)
    with ThreadPoolExecutor(max_workers=2) as pool:
        job = pool.submit(post, "/jobs", "export-r1", dict(kind="export", baseRevision="r1"))
        assert held.wait(8)
        change = pool.submit(post, "/edits", "edit", edit)
        statuses = job.result(timeout=12)[0], change.result(timeout=12)[0]
    observed = totals()
    print("overlap", bool(waiting), statuses, observed)
    assert waiting and statuses == (202, 200) and observed == (1, 1, 1, 0)
    with projects.connect() as db:
        assert db.execute("SELECT revision,snapshot->>'revision' FROM exports").fetchone() == ("r1", "r1")


@pytest.mark.parametrize("field,bad", [("fromSourceUs", False), ("fromSourceUs", 0.0),
                                       ("toSourceUs", 1000000.0)])
def test_replay_type(api, field, bad):
    post, edit = api
    assert post("/edits", "edit", edit)[0] == 200
    invalid = dict(edit, commands=[edit["commands"][0] | {field: bad}])
    status, _ = post("/edits", "edit", invalid)
    print("invalid", repr(bad), status, totals())
    assert status == 422 and totals() == (1, 0, 0, 0)


def test_duplicates(api):
    post, edit = api
    with ThreadPoolExecutor(max_workers=4) as pool:
        edits = list(pool.map(lambda _: post("/edits", "edit", edit), range(4)))
        assert all(item == edits[0] and item[0] == 200 for item in edits)
        body = dict(kind="export", baseRevision="r2")
        jobs = list(pool.map(lambda _: post("/jobs", "export-r2", body), range(4)))
        assert all(item[0] == 202 and item[1]["jobId"] == jobs[0][1]["jobId"] for item in jobs)
    for route, key, request, code in [
            ("/jobs", "export-r2", dict(body, baseRevision="r1"), "KEY_CONFLICT"),
            ("/edits", "edit", dict(edit, groupId="tab-b"), "KEY_CONFLICT"),
            ("/edits", "second-tab", dict(edit, groupId="tab-b"), "REVISION_CONFLICT")]:
        status, detail = post(route, key, request)
        assert status == 409 and detail["code"] == code
        if code == "REVISION_CONFLICT":
            assert detail["currentRevision"] == "r2"
    print("duplicates", totals())
    assert totals() == (1, 1, 1, 0)
