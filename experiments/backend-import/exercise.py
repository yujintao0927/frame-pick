"""Drive the disposable loopback service with its own synthetic fixtures only."""
import argparse
import hashlib
from http.client import HTTPConnection
import json
import logging
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import time


def read_receipt(runtime, job):
    """Local experiment only. Recover a missing copy without requesting another export."""
    key = job["jobId"]
    if job["state"] != "succeeded" or not re.fullmatch(r"export-[0-9a-f]{32}", key):
        raise ValueError("Expected a successful E01 export")
    path = runtime / "receipts" / (key+".json")
    record = None
    for _ in range(10):
        try:
            record = json.loads(path.read_text(encoding="utf8"))
            break
        except FileNotFoundError:
            time.sleep(.1)
        except (OSError, ValueError):
            break
    if not isinstance(record, dict):
        logging.warning("Receipt copy unavailable for successful export %s; reading database", key)
        container = (runtime / "container-id").read_text(encoding="ascii").strip()
        if not re.fullmatch(r"[0-9a-f]{64}", container):
            raise ValueError("Invalid experiment container ID")
        sql = ("BEGIN READ ONLY; SELECT evidence FROM exports WHERE state='succeeded' "
               f"AND id='{key}'; COMMIT;")
        data = subprocess.check_output(["docker", "exec", container, "psql", "-XqAt",
                                        "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-c", sql],
                                       timeout=10)
        record = json.loads(data)
    if any(record.get(k) != job[k] for k in ("jobId","revision","sha256")):
        raise ValueError("Evidence does not match successful export")
    return record


def pcm_digest(video):
    with TemporaryDirectory() as folder:
        path = Path(folder) / "r2.mp4"
        path.write_bytes(video)
        pcm = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-xerror",
                                       "-protocol_whitelist", "file", "-i", str(path),
                                       "-map", "0:a:0", "-f", "f32le", "-"], timeout=20)
    assert len(pcm) == 528000 * 4
    return hashlib.sha256(pcm).hexdigest()


def check_captions(call, evidence, e01, history_path, artifact_url, baseline):
    history = json.loads(history_path.read_text(encoding="utf8"))
    inputs = json.loads(history_path.with_name("captions.json").read_text(encoding="utf8"))
    assert history["save"] == inputs["correction"]
    audio = {"r2": pcm_digest(baseline)}
    assert audio["r2"] == inputs["pcmSHA256"]["r2-regular"]
    trace, exports = [], []
    for step in history["edits"]:
        body = history[step["body"]]
        response = call("/edits", body, step["key"], step["status"])
        if "receipt" in step:
            assert response == history[step["receipt"]]
        else:
            assert response["code"] == step["code"]
            assert response.get("currentRevision") == step.get("currentRevision")
        head = call("")
        assert head == history[step["head"]]
        trace.append(dict(key=step["key"], body=body, status=step["status"],
                          response=response, head=head["revision"]))
        if head["revision"] not in audio:
            # Read the original fixed artifact, never advertise it as a captioned export.
            current = call(artifact_url)
            assert current == baseline
            audio[head["revision"]] = pcm_digest(current)
            assert audio[head["revision"]] == audio["r2"]
            request = dict(kind="export", baseRevision=head["revision"])
            error = call("/jobs", request, "reject-"+head["revision"], 422)
            assert "artifactId" not in error and "jobId" not in error
            exports.append(dict(body=request, status=422, code=error["code"]))
    assert exports == history["exports"]
    snapshots = {rev:call("/revisions/"+rev) for rev in history["history"]}
    assert snapshots == dict(r1=e01["project"], r2=e01["editedProject"], r3=history["r3"], r4=history["r4"])
    report = dict(edits=trace, snapshots=snapshots, exports=exports, r2PcmByHead=audio)
    (evidence / "caption-history.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                                   encoding="utf8")
    print("Caption history:", list(snapshots), "unchanged r2 PCM:", audio["r2"], flush=True)


def exercise(runtime, port, evidence, contract, caption_history=None):
    token = (runtime / "token").read_text(encoding="ascii")
    folder = runtime / "sources"
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    expected = json.loads(contract.read_text(encoding="utf8"))
    evidence.mkdir(exist_ok=False)

    def call(path, body=None, key=None, status=200, byte_range=None):
        headers = {"Authorization": "Bearer " + token}
        if key:
            headers["Idempotency-Key"] = key
        if byte_range:
            headers["Range"] = byte_range
        method = "GET"
        if isinstance(body, bytes):
            method = "PUT"
            headers["X-Part-SHA256"] = hashlib.sha256(body).hexdigest()
        elif body is not None:
            method = "POST"
            headers["Content-Type"] = "application/json"
            body = json.dumps(body)
        conn = HTTPConnection("127.0.0.1", port, timeout=20)
        try:
            conn.request(method, "/api/v1/projects/synthetic-E01"+path, body, headers)
            response = conn.getresponse()
            data = response.read()
            assert response.status == status, (path,response.status,data[:250])
            return data if response.getheader("Content-Type") == "video/mp4" else json.loads(data)
        finally:
            conn.close()

    def wait(path, target):
        for _ in range(450):
            row = call(path)
            if row["state"] == target:
                return row
            assert row["state"] not in ("failed","cancelled"), row
            time.sleep(.2)
        raise TimeoutError(path)

    assert call("", status=404)["code"] == "PROJECT_NOT_GENERATED"
    pending = []
    for source in "jgcaifdbhe":
        info = manifest["sources"][source]
        data = (folder / info["ref"]).read_bytes()
        body = dict(sourceId=source, sha256=info["digestRef"], bytes=len(data))
        session = call("/uploads", body, source, 201)
        path = "/uploads/" + session["uploadId"]
        size = session["partSize"]
        parts = []
        for n, start in enumerate(range(0,len(data),size),1):
            part = call(path+f"/parts/{n}", data[start:start+size])
            if n == 1:
                assert call(path)["parts"] == [part]
                assert call("/uploads", body, source)["uploadId"] == session["uploadId"]
            parts.append(dict(n=n, sha256=part["sha256"]))
        receipt = call(path+"/complete", dict(parts=parts,sha256=info["digestRef"]),
                       "finish-"+source, 202)
        pending.append("/jobs/"+receipt["jobId"])
    for path in pending:
        job = wait(path, "succeeded")
        assert wait("/assets/"+job["assetId"]+"/verification", "succeeded")["usable"]
    assert len(call("/uploads")["items"]) == 10
    r1 = call("/generate", {}, "generate")
    assert r1 == expected["project"]
    print("10 verified, B1", [c["id"] for c in r1["clips"]], flush=True)
    for rev in ("r1","r2"):
        if rev == "r2":
            assert call("/edits", expected["edit"], "cut") == expected["receipt"]
            assert call("/edits", expected["edit"], "cut") == expected["receipt"]
            assert call("/edits", expected["edit"], "stale", 409)["currentRevision"] == "r2"
            assert call("") == expected["editedProject"]
            assert call("/revisions/r1") == r1
        body = dict(kind="export", baseRevision=rev)
        queued = call("/jobs",body,rev,202)
        assert call("/jobs",body,rev,202) == queued
        job = wait("/jobs/"+queued["jobId"], "succeeded")
        url = "/artifacts/"+job["artifactId"]
        data = call(url)
        assert hashlib.sha256(data).hexdigest() == job["sha256"]
        assert call(url,status=206,byte_range="bytes=0-99") == data[:100]
        (evidence / (rev+".mp4")).write_bytes(data)
        (evidence / (rev+".json")).write_text(json.dumps(dict(
            job=job, project=call("/revisions/"+rev))), encoding="utf8")
        record = read_receipt(runtime, job)
        assert [r["sourceId"] for r in record["bindings"]] == list("ajgdhi")
        assert record["verifyResult"]["frames"] == (300 if rev=="r1" else 275)
        assert record["verifyResult"]["samples"] == (576000 if rev=="r1" else 528000)
        (evidence / (rev+"-receipt.json")).write_text(json.dumps(record), encoding="utf8")
        print(rev, job, flush=True)
        if rev == "r2" and caption_history:
            check_captions(call, evidence, expected, caption_history, url, data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("runtime", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--port", type=int, default=18761)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--caption-history", type=Path)
    args = parser.parse_args()
    exercise(args.runtime, args.port, args.evidence, args.contract, args.caption_history)
