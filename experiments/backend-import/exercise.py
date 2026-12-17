"""Drive the disposable loopback service with its own synthetic fixtures only."""
import argparse
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import time


def exercise(runtime, port, evidence, contract):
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
        receipt = runtime / "receipts" / (job["jobId"]+".json")
        for _ in range(50):
            if receipt.exists():
                break
            time.sleep(.1)
        record = json.loads(receipt.read_text(encoding="utf8"))
        assert record["sha256"] == job["sha256"] and record["revision"] == rev
        assert [r["sourceId"] for r in record["bindings"]] == list("ajgdhi")
        assert record["verifyResult"]["frames"] == (300 if rev=="r1" else 275)
        assert record["verifyResult"]["samples"] == (576000 if rev=="r1" else 528000)
        (evidence / (rev+"-receipt.json")).write_text(json.dumps(record), encoding="utf8")
        print(rev, job, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("runtime", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--port", type=int, default=18761)
    parser.add_argument("--contract", type=Path, required=True)
    args = parser.parse_args()
    exercise(args.runtime, args.port, args.evidence, args.contract)
