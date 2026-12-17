import {isDeepStrictEqual as equal} from "node:util";

function check(ok, reason) {
  if (!ok) throw new Error(reason);
}

// Local trace, not an API implementation. Lost responses still commit on the server.
export function checkRecovery(trace, {edit, receipt, verifyResult}) {
  const {changed, edits, exports, committed} = trace;
  check(equal(changed, {...edit, groupId:"tab-b"}), "BODY");
  const [firstEdit, retry, conflict, other] = edits;
  check(firstEdit.lost && !retry.lost && firstEdit.body === "edit" && retry.body === "edit" &&
    edit.groupId === firstEdit.key && firstEdit.key === retry.key &&
    retry.key === conflict.key && other.key === changed.groupId &&
    conflict.body === "changed" && other.body === "changed", "EDIT_ACK");
  const versions = [edit.baseRevision], saved = new Map();
  let visible = edit.baseRevision;
  for (const step of edits) {
    const body = {edit, changed}[step.body];
    if (!saved.has(step.key) && body.baseRevision === versions.at(-1)) {
      versions.push(receipt.revision);
      saved.set(step.key, body);
    }
    if (equal(saved.get(step.key), body)) {
      if (!step.lost) visible = receipt.revision;
      check(step.status === 200 && step.receipt === "receipt" && step.visible === visible, "EDIT_ACK");
    } else {
      check(step.status === 409 && !("receipt" in step), "EDIT_ACK");
      if (saved.has(step.key)) check(step.code === "KEY_CONFLICT", "EDIT_ACK");
      else check(step.code === "REVISION_CONFLICT" && step.currentRevision === versions.at(-1), "EDIT_ACK");
    }
  }

  const [first, replay] = exports;
  check(first.lost && !replay.lost && first.key === replay.key && equal(first.body, replay.body), "JOB_ACK");
  const jobs = new Map();
  for (const {key, body, response, status, code} of exports) {
    if (!jobs.has(key)) {
      check(equal(body, {kind:"export", baseRevision:visible}), "JOB_ACK");
      jobs.set(key, {body, jobId:response.jobId});
    }
    const original = jobs.get(key);
    if (equal(original.body, body)) {
      check(status === 202 && original.jobId &&
        equal(response, {jobId:original.jobId, state:"queued", seq:1}), "JOB_ACK");
    } else check(status === 409 && code === "KEY_CONFLICT" && !response, "JOB_ACK");
  }
  check(equal(committed, {revisions:versions, jobs:Array.from(jobs.values(), j => j.jobId)}), "COUNT");

  const active = replay.response.jobId;
  for (const {intent, jobId, requests} of trace.refresh) {
    const expected = [];
    if (intent !== null) {
      check(intent === 0 && (jobId === null || jobId === active), "RESUME");
      if (jobId === null) expected.push("POST /jobs");
      expected.push("GET /jobs/" + active);
    }
    check(equal(requests, expected), "RESUME");
  }

  let seq = -1;
  const accepted = [];
  trace.poll.forEach((event, index) => {
    const refs = ["revision", "baseRevision"].filter(key => key in event);
    if (!refs.length || refs.some(key => event[key] !== visible) || event.jobId !== active ||
        !Number.isSafeInteger(event.seq) || event.seq <= seq) return;
    accepted.push(index);
    seq = event.seq;
  });
  check(equal(trace.accepted, accepted), "CURSOR");
  const {artifactId, sha256, state} = trace.poll[accepted.at(-1)];
  check(state === "succeeded" && artifactId && sha256 === verifyResult.digestRef &&
    visible === versions.at(-1) && visible === first.body.baseRevision &&
    equal(trace.download, {artifactId, "X-Revision":visible, ETag:'"'+sha256+'"'}), "DOWNLOAD");
}
