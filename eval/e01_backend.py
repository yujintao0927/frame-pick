"""Run only against a fresh disposable backend database and synthetic E01 sources."""
import argparse
import json
import os
import secrets
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from e01_check import decode, load, project, receipt, require, sha


def main():
    parser = argparse.ArgumentParser()
    for name in ("backend", "sources", "contract", "media_python", "worker"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.backend.resolve()))
    from fastapi.testclient import TestClient
    import projects
    import serve
    import service
    import worker
    from temporary import database

    cmd = [str(args.media_python.resolve()), "-B", str(args.worker.resolve())]
    contract = load(args.contract)
    manifest = load(args.sources / "manifest.json")["sources"]
    require(set(manifest) == set("abcdefghij"), "ten synthetic sources required")
    token = secrets.token_hex(24)
    prefix = projects.P
    for key, source in manifest.items():
        file = args.sources / (key + ".mov")
        require(source["ref"] == file.name and source["digestRef"] == sha(file), "source digest")
        source["size"] = file.stat().st_size
    serve.app.state.manifest = manifest
    with database() as dsn, patch.dict(os.environ, FP_EXPERIMENT_DB=dsn):
        with service.connect() as db:
            db.execute((args.backend / "e01.sql").read_text(encoding="utf8"))
            db.execute("INSERT INTO sessions VALUES (%s,'alice')", (service.digest(token.encode()),))
        with TestClient(serve.app, headers={"Authorization": "Bearer " + token}) as client:
            def post(route, body, key):
                response = client.post(prefix + route, json=body, headers={"Idempotency-Key": key})
                require(response.is_success, f"{route} HTTP {response.status_code}")
                return response.json()

            assets = {}
            for key, entry in manifest.items():
                data = (args.sources / entry["ref"]).read_bytes()
                new = post("/uploads", dict(sourceId=key, name=entry["ref"], bytes=len(data),
                                            sha256=entry["digestRef"]), "open-" + key)
                url = "/uploads/" + new["uploadId"]
                parts = []
                size = new["partSize"]
                for n, offset in enumerate(range(0, len(data), size), 1):
                    chunk = data[offset:offset + size]
                    checksum = service.digest(chunk)
                    response = client.put(prefix + url + f"/parts/{n}", content=chunk,
                                          headers={"X-Part-SHA256": checksum})
                    require(response.is_success, "part upload")
                    parts.append(dict(n=n, sha256=checksum))
                post(url + "/complete", dict(sha256=entry["digestRef"], parts=parts), "done-" + key)
                ticket = worker.claim()
                assembled = worker.assemble(ticket)
                require(assembled == data, "assembled source")
                probe_error = worker.probe(assembled, False)
                require(worker.finish(ticket, probe_error) and not probe_error, f"probe {key} {probe_error}")
                worker.verify_next()
                snapshot = client.get(prefix + url).json()
                require(snapshot.get("state") == "ready", "upload not ready " + key)
                assets[key] = snapshot["assetId"]

            original = post("/generate", {}, "generate")
            project(original, "r1")
            require(original == contract["project"], "B1 project")
            edit_receipt = post("/edits", contract["edit"], "edit1")
            require(edit_receipt == contract["receipt"], "edit receipt")
            require(post("/edits", contract["edit"], "edit1") == edit_receipt, "edit replay")
            invalid_replays = []
            for bad in (False, 0.0):
                command = dict(contract["edit"]["commands"][0], fromSourceUs=bad)
                response = client.post(prefix + "/edits", json=dict(contract["edit"], commands=[command]),
                                       headers={"Idempotency-Key": "edit1"})
                if response.status_code not in (409, 422):
                    invalid_replays.append((bad, response.status_code))
            project(client.get(prefix).json(), "r2")
            require(client.get(prefix + "/revisions/r1").json() == original, "r1 overwritten")
            require(client.post(prefix + "/edits", json=contract["edit"],
                                headers={"Idempotency-Key": "stale"}).status_code == 409,
                    "stale edit accepted")

            def queue(rev, key):
                return post("/jobs", dict(kind="export", baseRevision=rev), key)["jobId"]

            for rev in ("r1", "r2"):
                with ThreadPoolExecutor(max_workers=4) as pool:
                    jobs = list(pool.map(lambda _: queue(rev, "export-" + rev), range(4)))
                    require(len(set(jobs)) == 1, "duplicate concurrent jobs")
                    job = jobs[0]
                    list(pool.map(projects.run_export, [cmd] * 4))
                require(queue(rev, "export-" + rev) == job, "duplicate export")
                latest = client.get(prefix + "/jobs/" + job).json()
                require(latest["state"] == "succeeded" and latest["seq"] > 1
                        and latest["jobId"] == job and latest["revision"] == rev, "recovered job")
                with service.connect() as db:
                    totals = db.execute("SELECT count(*),count(DISTINCT plan),count(result),"
                                        "count(evidence) FROM exports WHERE revision=%s", (rev,)).fetchone()
                    require(totals == (1, 1, 1, 1), f"registration totals {totals}")
                    state, plan, epoch, evidence, code = db.execute(
                        "SELECT state,plan,epoch,evidence,code FROM exports WHERE id=%s", (job,)).fetchone()
                require(state == "succeeded" and epoch == 1, f"export {rev} {state} {code}")
                require((evidence["jobId"], evidence["revision"], evidence["planId"], evidence["epoch"])
                        == (job, rev, plan, epoch), "stale evidence")
                for row in evidence["bindings"]:
                    key = row["sourceId"]
                    require(row["assetId"] == assets[key] and row["digestRef"] == manifest[key]["digestRef"]
                            and row["permissionVersion"] == row["verificationEpoch"] == 1, "source binding")
                response = client.get(prefix + "/artifacts/" + job)
                require(response.status_code == 200 and response.headers["X-Revision"] == rev, "artifact")
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "video.mp4"
                    path.write_bytes(response.content)
                    measured = decode(path, rev)
                receipt(evidence, job, measured, manifest)
                print(json.dumps(dict(measured, jobs=totals[0], registered=totals[2], epoch=epoch)), flush=True)

            # Inject a real DB change after both subprocesses, before final registration.
            actual_render = projects.render_verified

            def revoke_after_verify(*args, **kwargs):
                result = actual_render(*args, **kwargs)
                with service.connect() as db:
                    changed = db.execute("UPDATE sources SET can_render=false,version=version+1 "
                                         "WHERE source='d' AND can_render").rowcount
                    require(changed == 1, "fault injection")
                return result

            blocked = queue("r2", "revoke-d")
            with patch.object(projects, "render_verified", revoke_after_verify):
                projects.run_export(cmd)
            with service.connect() as db:
                status = db.execute("SELECT state,code,result IS NULL,digest IS NULL,evidence IS NULL "
                                    "FROM exports WHERE id=%s", (blocked,)).fetchone()
            require(status == ("failed", "SOURCE_NOT_AVAILABLE", True, True, True), "unsafe_registration")
            require(client.get(prefix + "/artifacts/" + blocked).status_code == 404, "blocked download")
            require(client.get(prefix + "/artifacts/" + job).status_code == 409, "revoked download")
            print(json.dumps(dict(revoked="d", state=status[0], code=status[1], registered=0)))
            require(not invalid_replays, f"invalid edit replay accepted: {invalid_replays}")


if __name__ == "__main__":
    main()
