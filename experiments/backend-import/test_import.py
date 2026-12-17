"""Only synthetic, disposable fixtures. No existing database is accepted."""
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import secrets
import subprocess
import sys
import time

from fastapi.testclient import TestClient
import imageio_ffmpeg
import psycopg
import pytest

import service
import worker

HERE = Path(__file__).parent
P = "/api/v1/projects/demo"
U = P + "/uploads/u1"
KEY = {"Idempotency-Key": "complete-1"}


def check_contract(name, actual, section="import"):
    path = os.getenv("FP_M1_CONTRACT")
    if not path:
        return
    expected = json.loads(Path(path).read_text(encoding="utf8"))[section][name]

    def compare(sample, value):
        assert sample.keys() == value.keys()
        for k, v in sample.items():
            if isinstance(v, dict):
                compare(v, value[k])
            elif k.endswith("Id"):
                assert isinstance(value[k], str) and value[k]
            elif k == "seq":
                assert type(value[k]) is int and value[k] > 0
            else:
                assert value[k] == v
    compare(expected, actual)


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture(scope="module")
def database():
    password = secrets.token_hex(24)
    env = dict(os.environ, POSTGRES_PASSWORD=password)
    container = subprocess.check_output([
        "docker", "run", "--rm", "-d", "--pull=never", "-p", "127.0.0.1::5432",
        "--tmpfs", "/var/lib/postgresql/data", "-e", "POSTGRES_PASSWORD",
        "postgres:16-alpine"
    ], env=env, text=True).strip()
    try:
        port = subprocess.check_output(["docker", "port", container, "5432/tcp"],
                                       text=True).strip().split(":")[-1]
        dsn = f"postgresql://postgres:{password}@127.0.0.1:{port}/postgres"
        for _ in range(100):
            try:
                with psycopg.connect(dsn, connect_timeout=2) as db:
                    db.execute((HERE / "schema.sql").read_text())
                break
            except psycopg.OperationalError:
                time.sleep(.2)
        else:
            pytest.fail("Temporary PostgreSQL did not start")
        yield dsn
    finally:
        subprocess.run(["docker", "rm", "-f", container], check=True)


@pytest.fixture
def client(database, monkeypatch):
    monkeypatch.setenv("FP_EXPERIMENT_DB", database)
    token = secrets.token_hex(24)
    with service.connect() as db:
        db.execute("truncate uploads, parts, jobs, assets, sessions, permission, processing")
        db.execute("insert into sessions values (%s,'alice'),(%s,'bob')",
                   (sha(token.encode()), sha(b'other')))
    with TestClient(service.app, headers={"Authorization": "Bearer " + token}) as c:
        yield c


@pytest.fixture(scope="module")
def video():
    return subprocess.check_output([
        imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
        "-i", "testsrc2=size=64x48:rate=5:duration=1", "-c:v", "mpeg4",
        "-f", "matroska", "pipe:1"
    ])


def seed(data, digest=None):
    with service.connect() as db:
        db.execute("insert into uploads(id,owner,project,size,digest) values "
                   "('u1','alice','demo',%s,%s)", (len(data), digest or sha(data)))
    return [data[i:i+1024] for i in range(0, len(data), 1024)]


def put(c, n, data):
    return c.put(f"{U}/parts/{n}", content=data, headers={"X-Part-SHA256": sha(data)})


def manifest(chunks, digest=None):
    return {"sha256": digest or sha(b''.join(chunks)),
            "parts": [{"n": i, "sha256": sha(b)} for i, b in enumerate(chunks, 1)]}


def submit(c, data, digest=None):
    chunks = seed(data, digest)
    for n, block in enumerate(chunks, 1):
        assert put(c, n, block).status_code == 200
    result = c.post(U + "/complete", headers=KEY, json=manifest(chunks, digest))
    assert result.status_code == 202
    return P + "/jobs/" + result.json()["jobId"]


def run_worker(*args):
    subprocess.run([sys.executable, "-B", str(HERE / "worker.py"), *args],
                   check=True, timeout=30)


def test_parts_and_concurrent_complete(client, video):
    chunks = seed(video)
    assert len(chunks) > 1
    assert client.get(U, headers={"Authorization": ""}).status_code == 401
    assert client.get(U, headers={"Authorization": "Bearer other"}).status_code == 404
    assert client.get(U.replace("demo", "x")).status_code == 404
    assert client.put(U+"/parts/1", content=chunks[0],
                      headers={"X-Part-SHA256": sha(b'x')}).status_code == 422
    for n in reversed(range(2, len(chunks)+1)):
        assert put(client, n, chunks[n-1]).status_code == 200
    body = manifest(chunks)
    def complete(_):
        return client.post(U+"/complete", headers=KEY, json=body)
    assert complete(0).json()["missingParts"] == [1]
    assert len(client.get(U).json()["parts"]) == len(chunks)-1
    with ThreadPoolExecutor(4) as pool:
        replies = list(pool.map(lambda _: put(client, 1, chunks[0]), range(4)))
        assert all(r.status_code == 200 and r.json() == replies[0].json() for r in replies)
        assert put(client, 1, bytes(1024)).status_code == 409
        results = list(pool.map(complete, range(4)))
    receipt = results[0].json()
    check_contract("complete", {"status": results[0].status_code, "body": receipt})
    assert all(r.status_code == 202 and r.json() == receipt for r in results)
    assert receipt["state"] == "uploaded"
    job = P+"/jobs/"+receipt["jobId"]
    assert client.get(job).json()["state"] == "queued"
    assert client.get(job, headers={"Authorization": "Bearer other"}).status_code == 404
    assert client.post(U+"/complete", headers=KEY, json={**body, "parts":[]}).status_code == 409
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: run_worker(), range(2)))
    ready = client.get(job).json()
    check_contract("ready", ready)
    assert ready["uploadState"] == "ready" and ready["assetId"]
    assert complete(0).json() == receipt
    with service.connect() as db:
        assert db.execute("select count(*) from jobs").fetchone()[0] == 1
        assert db.execute("select count(*) from assets").fetchone()[0] == 1


@pytest.mark.parametrize("digest,code", [(None,"INVALID_MEDIA"), (sha(b'wrong'),"INTEGRITY")])
def test_terminal_failure(client, digest, code):
    job = submit(client, b"abc", digest)
    run_worker()
    result = client.get(job).json()
    if digest is None:
        check_contract("invalid", result)
    assert result["error"]["code"] == code and not result["error"]["retryable"]
    assert "assetId" not in result
    assert client.post(job+"/retry", headers=KEY).status_code == 409


def test_probe_retry(client, video):
    job = submit(client, video)
    run_worker("--unavailable")
    failed = client.get(job).json()
    check_contract("unavailable", failed)
    assert failed["error"]["retryable"] and failed["error"]["code"] == "PROBE_UNAVAILABLE"
    assert failed["uploadState"] == "probe_failed" and "assetId" not in failed
    with service.connect() as db:
        db.execute("delete from parts")
    retry = client.post(job+"/retry", headers=KEY)
    check_contract("retry", {"status": retry.status_code, "body": retry.json()})
    assert retry.status_code == 202
    new = retry.json()["jobId"]
    assert new != failed["jobId"] and client.get(U).json()["jobId"] == new
    assert client.post(job+"/retry", headers=KEY).json() == retry.json()
    run_worker()
    latest = client.get(U).json()
    check_contract("latest", {k: latest[k] for k in ("uploadId", "jobId")})
    recovered = client.get(P+"/jobs/"+new).json()
    check_contract("recovered", recovered)
    assert recovered["assetId"]
    assert client.get(job).json() == failed


def test_reclaim(client, video):
    job = submit(client, video)
    old = worker.claim()
    assert worker.assemble(old) == video
    probing = client.get(job).json()
    assert probing["uploadState"] == "probing" and "assetId" not in probing
    with service.connect() as db:
        db.execute("update jobs set deadline=clock_timestamp()-interval '1 second'")
    assert not worker.finish(old, "INVALID_MEDIA")
    run_worker()
    assert not worker.finish(old, "INVALID_MEDIA")
    ready = client.get(job).json()
    assert ready["uploadState"] == "ready" and ready["seq"] > probing["seq"]


def test_write_authorization(client):
    chunks = seed(b"abc")
    other = {"Authorization": "Bearer other"}
    assert client.put(U+"/parts/1", content=b"abc",
                      headers={**other, "X-Part-SHA256": sha(b"abc")}).status_code == 404
    assert client.get(U).json()["parts"] == []
    assert put(client, 1, b"abc").status_code == 200
    assert client.post(U+"/complete", headers={**KEY, **other},
                       json=manifest(chunks)).status_code == 404
    assert client.get(U).json()["state"] == "open"


@pytest.mark.parametrize("cut", [False, True])
def test_verify_after_probe(client, tmp_path, cut):
    path = tmp_path / "synthetic.mp4"
    subprocess.run([
        imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i",
        "testsrc2=size=160x120:rate=25:duration=2", "-f", "lavfi", "-i",
        "sine=frequency=440:duration=2", "-c:v", "mpeg4", "-c:a", "aac",
        "-movflags", "+faststart", str(path)
    ], check=True)
    payload = path.read_bytes()
    if cut:
        payload = payload[:len(payload)//2]
    # Both streams must actually yield a frame, even in the truncated control.
    for stream in ("a", "v"):
        subprocess.run([
            imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-xerror",
            "-f", "mov", "-i", "pipe:0", "-map", f"0:{stream}:0",
            f"-frames:{stream}", "1", "-abort_on", "empty_output", "-f", "null", "-"
        ], input=payload, check=True)
    job = submit(client, payload)
    run_worker()
    ready = client.get(job).json()
    assert ready["uploadState"] == "ready"
    url = P+"/assets/"+ready["assetId"]+"/verification"
    pending = client.get(url).json()
    assert pending["state"] == "pending"
    check_contract("pending", pending, "verification")
    assert client.get(url, headers={"Authorization": "Bearer other"}).status_code == 404
    run_worker("--verify-next")
    result = client.get(url).json()
    check_contract("failed" if cut else "succeeded", result, "verification")
    assert result["stage"] == "verify" and result["assetId"] == ready["assetId"]
    if cut:
        assert result["state"] == "failed" and not result["usable"]
        assert result["error"]["code"] == "DECODE_FAILED"
        assert result["error"]["retryable"] is False
    else:
        assert result["state"] == "succeeded" and result["usable"]
    assert client.get(job).json() == ready


def test_inconsistent_success(client, video):
    job = submit(client, video)
    run_worker()
    asset = client.get(job).json()["assetId"]
    with service.connect() as db:
        db.execute("UPDATE assets SET verification='succeeded',error='{}'")
    result = client.get(P+"/assets/"+asset+"/verification").json()
    assert result["usable"] is False and "error" in result


def test_verification_scenarios():
    from processing import verified
    path = os.getenv("FP_M1_CONTRACT")
    if path:
        fixtures = json.loads(Path(path).read_text(encoding="utf8"))
        v = fixtures["verification"]
        for case in v["scenarios"]:
            asset = fixtures["import"][case["current"]]["assetId"]
            current = None
            actual = [verified(asset, current)]
            for event in case["events"]:
                if v[event]["assetId"] == asset:
                    current = v[event]
                actual.append(verified(asset, current))
            assert actual == case["allowed"]
    good = dict(assetId="a", stage="verify", state="succeeded", usable=True)
    assert verified("a", good)
    for change in (dict(assetId="b"), dict(stage="probe"), dict(usable=1),
                   dict(error=None), dict(error={}), dict(state="failed")):
        assert not verified("a", {**good, **change})
