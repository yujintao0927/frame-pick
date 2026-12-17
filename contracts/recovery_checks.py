"""Replay the E01 lost-response trace in memory. No HTTP or database."""
from e01_checks import require, same


def check_recovery(trace, e01):
    edit, receipt = e01["edit"], e01["receipt"]
    same(trace["changed"], dict(edit, groupId="tab-b"), "BODY")
    bodies = {"edit": edit, "changed": trace["changed"]}
    first_edit, retry, conflict, other = trace["edits"]
    require(first_edit["lost"] and not retry["lost"] and first_edit["body"] == retry["body"] == "edit"
            and edit["groupId"] == first_edit["key"] == retry["key"] == conflict["key"]
            and other["key"] == trace["changed"]["groupId"] and conflict["body"] == other["body"] == "changed",
            "EDIT_ACK")
    head = visible = edit["baseRevision"]
    revisions, ledger = [head], {}
    for step in trace["edits"]:
        key, body = step["key"], bodies[step["body"]]
        if key not in ledger and body["baseRevision"] == head:
            ledger[key] = body
            head = receipt["revision"]
            revisions.append(head)
        if key in ledger and ledger[key] == body:
            if not step["lost"]:
                visible = head
            require(step["status"] == 200 and step.get("receipt") == "receipt"
                    and step["visible"] == visible, "EDIT_ACK")
        else:
            require(step["status"] == 409 and "receipt" not in step, "EDIT_ACK")
            if key in ledger:
                require(step["code"] == "KEY_CONFLICT", "EDIT_ACK")
            else:
                require(step["code"] == "REVISION_CONFLICT" and step.get("currentRevision") == head, "EDIT_ACK")

    first, replay = trace["exports"][:2]
    require(first["lost"] and not replay["lost"] and first["key"] == replay["key"]
            and first["body"] == replay["body"], "JOB_ACK")
    jobs = {}
    for step in trace["exports"]:
        key, body = step["key"], step["body"]
        if key not in jobs:
            same(body, dict(kind="export", baseRevision=visible), "JOB_ACK")
            jobs[key] = (body, step["response"]["jobId"])
        original, job = jobs[key]
        if original == body:
            require(step["status"] == 202 and job, "JOB_ACK")
            same(step["response"], dict(jobId=job, state="queued", seq=1), "JOB_ACK")
        else:
            require(step["status"] == 409 and step["code"] == "KEY_CONFLICT"
                    and "response" not in step, "JOB_ACK")
    same(trace["committed"], dict(revisions=revisions, jobs=[v[1] for v in jobs.values()]), "COUNT")

    job = replay["response"]["jobId"]
    for case in trace["refresh"]:
        requests = []
        if case["intent"] is not None:
            require(case["intent"] == 0 and case["jobId"] in (None, job), "RESUME")
            if case["jobId"] is None:
                requests.append("POST /jobs")
            requests.append("GET /jobs/" + job)
        same(case["requests"], requests, "RESUME")

    accepted, seq = [], -1
    for index, event in enumerate(trace["poll"]):
        versions = [event[k] for k in ("revision", "baseRevision") if k in event]
        n = event["seq"]
        if (event["jobId"] != job or not versions or any(r != visible for r in versions)
                or type(n) is not int or not seq < n < 2**53):
            continue
        seq = n
        accepted.append(index)
    same(trace["accepted"], accepted, "CURSOR")
    last = trace["poll"][accepted[-1]]
    digest = e01["verifyResult"]["digestRef"]
    require(visible == head == first["body"]["baseRevision"] and last["state"] == "succeeded"
            and last.get("artifactId") and last.get("sha256") == digest, "DOWNLOAD")
    same(trace["download"], {"artifactId": last["artifactId"], "X-Revision": visible,
                             "ETag": f'"{digest}"'}, "DOWNLOAD")
