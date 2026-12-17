"""Fixed-version handoff against a real disposable E01 history."""
from copy import deepcopy
import json
import os

import pytest

from fastapi.testclient import TestClient

import projects
from processing import Refused
from service import connect


@pytest.fixture(scope="module")
def saved(tmp_path_factory):
    import trial
    out = tmp_path_factory.mktemp("saved")
    with trial.session(out):
        yield trial, out, trial.contracts(), trial.ordinary(out / "before.csv")
        assert trial.ordinary(out / "after.csv") == json.loads(
            (out / "ordinary/r2.json").read_text(encoding="utf8"))["job"]["artifactId"]
        assert (out / "after.csv").read_bytes() == (out / "before.csv").read_bytes()


pytestmark = pytest.mark.skipif(not os.getenv("FP_TRIAL_TEST"), reason="requires E01 sibling workspaces")


def test_history_handoff(saved, tmp_path):
    trial, out, inputs, source = saved
    with connect() as db:
        requests = trial.publish(db, inputs, source, tmp_path/"input")
    assert list(requests) == ["r4","r3","r2"]
    assert len({r["jobId"] for r in requests.values()}) == 3
    assert len({r["planId"] for r in requests.values()}) == 3
    assert (tmp_path/"input/base.mp4").read_bytes() == (out/"ordinary/r2.mp4").read_bytes()
    rows = json.loads((trial.CONTRACTS/"caption-trial.json").read_text(encoding="utf8"))["runs"]
    plans = {row["revision"]: row["planId"] for row in rows}
    assert {rev: request["planId"] for rev, request in requests.items()} == plans
    for rev, request in requests.items():
        assert request["project"]["revision"] == rev
        assert request["sourceArtifactId"] == source
        assert request["baseVideoRevision"] == "r2"
        assert request == json.loads((tmp_path/"input"/(rev+".json")).read_text(encoding="utf8"))
        assert request["visible"][5]["lines"][0].endswith("文件" if rev == "r3" else "文牛")


@pytest.mark.parametrize("sql", [
    "UPDATE revisions SET snapshot=(SELECT snapshot FROM revisions WHERE id='r4') WHERE id='r3'",
    "UPDATE revisions SET snapshot=jsonb_set(snapshot,'{caption,displayText}','\"other\"') WHERE id='r3'",
    "UPDATE exports SET result=substring(result from 1 for 40) WHERE revision='r2'",
    "UPDATE exports SET digest=repeat('0',64) WHERE revision='r2'",
    "UPDATE exports SET evidence=jsonb_set(evidence,'{epoch}','99') WHERE revision='r2'",
    "UPDATE exports SET evidence=jsonb_set(evidence,'{verifyResult,stage}','\"render\"') WHERE revision='r2'",
    "UPDATE exports SET state='failed' WHERE revision='r2'",
    "UPDATE sources SET can_render=false WHERE source='d'",
    "UPDATE sources SET can_read=false WHERE source='h'",
    "UPDATE sources SET version=version+1 WHERE source='i'",
    "UPDATE uploads SET original='bad' WHERE id=(SELECT upload FROM sources WHERE source='g')",
    "UPDATE assets SET epoch=epoch+1 WHERE upload=(SELECT upload FROM sources WHERE source='h')",
    "UPDATE assets SET verification='failed' WHERE upload=(SELECT upload FROM sources WHERE source='a')",
])
def test_refuse_before_handoff(saved, tmp_path, sql):
    trial, _, inputs, source = saved
    with connect() as db, db.transaction(force_rollback=True):
        assert db.execute(sql).rowcount == 1
        with pytest.raises((Refused, ValueError)):
            trial.publish(db, inputs, source, tmp_path/"refused")
    assert not list(tmp_path.iterdir())


def test_reject_other_artifact(saved, tmp_path):
    trial, _, inputs, _, = saved
    with connect() as db:
        other = db.execute("SELECT id FROM exports WHERE revision='r1'").fetchone()[0]
        with pytest.raises((Refused, ValueError)):
            trial.publish(db, inputs, other, tmp_path/"refused")
    assert not list(tmp_path.iterdir())


def test_equal_bytes_cannot_swap_receipts(saved, tmp_path):
    trial, _, inputs, source = saved
    with connect() as db:
        requests = trial.publish(db, inputs, source, tmp_path/"input")
    # Simulate receipts using the contract's hashes. No media process in this test.
    rows = json.loads((trial.CONTRACTS/"caption-trial.json").read_text(encoding="utf8"))["runs"]
    responses = {}
    for row in rows:
        rev = row["revision"]
        key = requests[rev]["jobId"]
        receipt = deepcopy(row)
        del receipt["download"]
        receipt.update(jobId=key, sourceArtifactId=source)
        receipt["result"].update(jobId=key, artifactId=key, seq=1)
        responses[rev] = receipt
        trial.verify(requests[rev], receipt, receipt["result"]["sha256"])
    checksum = responses["r4"]["result"]["sha256"]
    assert responses["r2"]["result"]["sha256"] == checksum
    with pytest.raises(ValueError):
        trial.verify(requests["r4"], responses["r2"], checksum)
    for field in ("jobId","planId","revision","baseRevision","artifactId"):
        bad = deepcopy(responses["r4"])
        bad["result"][field] = responses["r2"]["result"][field]
        with pytest.raises(ValueError):
            trial.verify(requests["r4"], bad, checksum)


def test_ordinary_exports_stay_r1_r2(saved):
    trial, out, inputs, source = saved
    with connect() as db:
        rows = db.execute("SELECT revision,id,state,digest IS NOT NULL,evidence IS NOT NULL "
                          "FROM exports ORDER BY revision,id").fetchall()
    assert [(row[0],row[2],row[3],row[4]) for row in rows] == [
        ("r1","succeeded",True,True), ("r2","succeeded",True,True)]
    assert rows[1][1] == source
    with TestClient(projects.app) as client:
        for rev in ("r3","r4"):
            response = client.post(projects.P+"/jobs", json=dict(kind="export",baseRevision=rev),
                                   headers={"Idempotency-Key":"ordinary-reject-"+rev})
            assert response.status_code == 422
            body = response.json()
            assert body["code"] == "INVALID_EXPORT"
            assert "jobId" not in body and "artifactId" not in body
    with connect() as db:
        assert db.execute("SELECT count(*) FROM exports").fetchone()[0] == 2


def test_verify_rejects_checksum_and_request_binding(saved, tmp_path):
    trial, out, inputs, source = saved
    with connect() as db:
        requests = trial.publish(db, inputs, source, tmp_path/"input")
    rows = json.loads((trial.CONTRACTS/"caption-trial.json").read_text(encoding="utf8"))["runs"]
    row = next(item for item in rows if item["revision"] == "r4")
    key = requests["r4"]["jobId"]
    receipt = deepcopy(row)
    del receipt["download"]
    receipt.update(jobId=key, sourceArtifactId=source)
    receipt["result"].update(jobId=key, artifactId=key, seq=1)
    trial.verify(requests["r4"], receipt, receipt["result"]["sha256"])
    with pytest.raises(ValueError):
        trial.verify(requests["r4"], receipt, "0" * 64)
    wrong = deepcopy(receipt)
    wrong["result"]["sha256"] = next(item for item in rows if item["revision"] == "r3")["result"]["sha256"]
    with pytest.raises(ValueError):
        trial.verify(requests["r4"], wrong, wrong["result"]["sha256"])
    bad_request = deepcopy(requests["r4"])
    bad_request["baseVideoRevision"] = "r4"
    with pytest.raises(ValueError):
        trial.verify(bad_request, receipt, receipt["result"]["sha256"])
