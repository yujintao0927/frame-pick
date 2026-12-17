"""T08. Faults affect only disposable attempts or the local receipt copy."""
import csv
import errno
import json
import os
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

import exercise
import projects
from service import connect, digest
from temporary import HERE, database
from test_e01 import EDIT, load_media, post, prepared

FAKE = [sys.executable, "-B", str(HERE / "fake_media.py"), "--fault"]
FAULTS = {
    "partial": ("render", "DIGEST_MISMATCH"),
    "render_failed": ("render", "MEDIA_FAILED"),
    "exit": ("render", "MISSING_OR_WRONG_RESULT"),
    "exit_after_result": ("render", "MEDIA_FAILED"),
    "failed": ("verify", "MEDIA_FAILED"),
    "short": ("verify", "INVALID_VERIFICATION"),
}


@pytest.fixture(scope="module")
def runtime(tmp_path_factory):
    return tmp_path_factory.mktemp("t08")


@pytest.fixture(scope="module")
def cluster(runtime):
    with database(runtime) as dsn:
        yield dsn


@pytest.fixture
def client(prepared):
    with connect() as db:
        db.execute("DELETE FROM exports")
        db.execute("""UPDATE revisions SET snapshot=snapshot ||
                   '{"projectId":"synthetic-E01","timeUnit":"us","schemaVersion":1,"overlays":[]}'::jsonb""")
    with TestClient(projects.app) as api:
        yield api


def counts():
    with connect() as db:
        return db.execute("""
            SELECT revision,id,epoch,state,count(result),count(digest),count(evidence)
            FROM exports GROUP BY id ORDER BY id
        """).fetchall()


def attempt(client, folder, key, command, revision="r1"):
    body = dict(kind="export", baseRevision=revision)
    queued = post(client, "/jobs", body, key)
    assert queued.status_code == 202
    job = queued.json()["jobId"]
    projects.run_export(command, folder)
    url = projects.P+"/jobs/"+job
    status = client.get(url).json()
    before = counts()
    assert post(client, "/jobs", body, key).json() == queued.json()
    assert projects.claim_export() is None
    assert counts() == before and client.get(url).json() == status
    assert status["revision"] == status["baseRevision"] == revision
    return status


def download(client, job):
    return client.get(projects.P+"/artifacts/"+job["jobId"])


def check_success(client, job):
    response = download(client, job)
    assert job["state"] == "succeeded" and "error" not in job
    assert job["artifactId"] == job["jobId"] and response.status_code == 200
    assert response.headers["X-Revision"] == job["revision"]
    assert response.headers["ETag"] == '"'+job["sha256"]+'"'
    assert digest(response.content) == job["sha256"]
    return response.content


def check_failures(client, folder, previous):
    original = check_success(client, previous)
    copy = folder / (previous["jobId"]+".json")
    receipt = copy.read_bytes()
    failed = []
    for fault, (stage, code) in FAULTS.items():
        job = attempt(client, folder, fault, FAKE+[fault])
        assert (job["state"],job["stage"],job["error"]["code"]) == ("failed",stage,code)
        assert "artifactId" not in job and "sha256" not in job
        assert download(client, job).status_code == 404
        assert not (folder / (job["jobId"]+".json")).exists()
        assert ("r1",job["jobId"],1,"failed",0,0,0) in counts()
        assert check_success(client, previous) == original and copy.read_bytes() == receipt
        failed.append(job)
    assert len(counts()) == 1 + len(FAULTS)
    return failed


def test_failed_attempts_keep_previous_download(client, tmp_path):
    first = attempt(client, tmp_path, "baseline", FAKE+["ok"])
    check_failures(client, tmp_path, first)


@pytest.mark.parametrize("raises", [True, False])
def test_receipt_short_write(client, tmp_path, monkeypatch, caplog, raises):
    original = Path.write_text

    def interrupted(path, content, **kwargs):
        if tmp_path in path.parents:
            written = original(path, content[:12], **kwargs)
            if raises:
                raise OSError(errno.ENOSPC, "controlled local copy failure", str(path))
            return written
        return original(path, content, **kwargs)

    monkeypatch.setattr(Path, "write_text", interrupted)
    job = attempt(client, tmp_path, "copy", FAKE+["ok"])
    check_success(client, job)
    assert counts() == [("r1",job["jobId"],1,"succeeded",1,1,1)]
    print(json.dumps(dict(job=job, files=[p.name for p in tmp_path.iterdir()], counts=counts())))
    assert not list(tmp_path.iterdir())
    assert "RECEIPT_COPY_FAILED" in caplog.text and job["jobId"] in caplog.text
    assert str(tmp_path) not in caplog.text


def test_missing_receipt_reads_committed_record(client, runtime, caplog):
    job = attempt(client, runtime / "missing", "missing", FAKE+["ok"])
    check_success(client, job)
    with connect() as db:
        expected = db.execute("SELECT evidence FROM exports").fetchone()[0]
    assert exercise.read_receipt(runtime, job) == expected
    assert "RECEIPT_COPY_FAILED" in caplog.text
    path = runtime / "receipts" / (job["jobId"]+".json")
    path.parent.mkdir(exist_ok=True)
    path.write_text('{"jobId": "', encoding="utf8")
    assert exercise.read_receipt(runtime, job) == expected
    path.write_text(json.dumps(dict(expected, jobId="other")), encoding="utf8")
    with pytest.raises(ValueError, match="does not match"):
        exercise.read_receipt(runtime, job)
    assert counts() == [("r1",job["jobId"],1,"succeeded",1,1,1)]


if os.getenv("FP_E01_SOURCES") and os.getenv("FP_MEDIA_WORKER"):
    def test_real_downloads_and_copy_recovery(client, runtime, tmp_path, caplog):
        load_media()
        folder = runtime / "receipts"
        folder.mkdir(exist_ok=True)
        command = [os.getenv("FP_MEDIA_PYTHON", sys.executable), "-B", os.environ["FP_MEDIA_WORKER"]]
        first = attempt(client, folder, "baseline", command)
        old = check_success(client, first)
        failures = check_failures(client, folder, first)

        # New intent after a failed render. A regular file cannot contain a receipt.
        blocked = runtime / "not-a-directory"
        blocked.write_bytes(b"protected")
        retry = attempt(client, blocked, "explicit-retry", command)
        assert retry["jobId"] != first["jobId"] and check_success(client, retry) == old
        assert blocked.read_bytes() == b"protected"
        warning, = [r.getMessage() for r in caplog.records if "RECEIPT_COPY_FAILED" in r.getMessage()]
        assert retry["jobId"] in warning and "state=succeeded" in warning and str(runtime) not in warning
        assert not (folder / (retry["jobId"]+".json")).exists()
        before = counts()
        recovered = exercise.read_receipt(runtime, retry)
        assert counts() == before
        assert client.post(projects.P+"/jobs/"+retry["jobId"]+"/cancel").json() == retry
        assert post(client, "/edits", EDIT, "cut").status_code == 200
        second = attempt(client, folder, "cut-export", command, "r2")
        assert check_success(client, second) != old and check_success(client, first) == old
        rows = counts()
        assert len(rows) == len(FAULTS)+3
        assert sum(row[4] for row in rows) == 3
        out = Path(os.environ.get("FP_T08_EVIDENCE", tmp_path / "evidence"))
        out.mkdir(exist_ok=False)
        with (out / "counts.csv").open("w", encoding="utf8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["revision","job_id","epoch","state","registered","hashes","receipts"])
            writer.writerows(rows)
        events = []
        cases = [("baseline",first), *zip(FAULTS, failures), ("copy_failure",retry), ("cut",second)]
        for case, job in cases:
            key = job["jobId"]
            rev, _, epoch, state, registered, hashes, receipts = next(r for r in rows if r[1] == key)
            assert client.get(projects.P+"/jobs/"+key).json() == job
            response = download(client, job)
            event = dict(case=case, jobId=key, revision=rev, epoch=epoch, state=state,
                         code=job.get("error",{}).get("code"), registered=registered, hashes=hashes,
                         receipts=receipts, snapshot=job, downloadStatus=response.status_code,
                         localCopy=(folder / (key+".json")).is_file())
            if state == "succeeded":
                assert (registered,hashes,receipts) == (1,1,1)
                record = recovered if case == "copy_failure" else exercise.read_receipt(runtime, job)
                with connect() as db:
                    assert db.execute("SELECT evidence FROM exports WHERE id=%s", (key,)).fetchone()[0] == record
                label = "retry" if case == "copy_failure" else rev
                event.update(sha256=digest(response.content), **{"X-Revision":response.headers["X-Revision"]})
                project = client.get(projects.P+"/revisions/"+rev).json()
                (out / (label+".mp4")).write_bytes(response.content)
                (out / (label+".json")).write_text(json.dumps(dict(job=job, project=project)), encoding="utf8")
                (out / (label+"-receipt.json")).write_text(json.dumps(record), encoding="utf8")
            else:
                assert (registered,hashes,receipts,response.status_code) == (0,0,0,404)
            events.append(event)
        report = dict(tasks=len(rows), previousBefore=digest(old), previousAfter=digest(download(client, first).content),
                      warning=warning, events=events)
        (out / "t08.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        print(json.dumps(dict(tasks=len(rows), previous=first["sha256"], retry=retry["jobId"])))
