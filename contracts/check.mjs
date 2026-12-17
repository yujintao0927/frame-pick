import {readFileSync} from "node:fs";
import {isDeepStrictEqual as equal} from "node:util";
import assert from "node:assert/strict";
import {checkE01} from "./e01_checks.mjs";
import {checkRecovery} from "./recovery_checks.mjs";
import {checkCaptions} from "./caption_checks.mjs";
import {checkCaptionHistory} from "./caption_history_checks.mjs";
import {checkCaptionTrial} from "./caption_trial_checks.mjs";

function check(ok, reason) {
  if (!ok) throw new Error(reason);
}

function checkTime(t) {
  if (t.next) {
    const {next, ...current} = t;
    check(current.sourceUs[1] === next.sourceUs[0], "RANGE");
    checkTime({...current, ...next});
  }
  const [lo, hi] = t.sourceUs.map(BigInt);
  const points = t.projectUs.map(BigInt);
  check(lo < hi && points.slice(1).every((x, i) => x > points[i]), "RANGE");
  const [on, od] = t.origin.map(BigInt);
  const offsets = [t.audio, t.video].map(s => {
    const [n, d] = s.timeBase.map(BigInt);
    return BigInt(s.firstPts) * n * od - on * d;
  });
  check(offsets.every(x => x >= 0n) && offsets.includes(0n), "ORIGIN");
  const [n, d] = t.video.timeBase.map(BigInt);
  // BigInt division truncates toward zero, including for negative timestamps.
  const ceil = (x, y) => x / y + (x % y > 0n ? 1n : 0n);
  const ticks = [lo, hi].map(x => ceil((on * 1000000n + x * od) * d, od * 1000000n * n));
  check(equal(ticks.map(String), t.ticks), "TICKS");
  const selected = t.video.pts.filter(p => ticks[0] <= BigInt(p) && BigInt(p) < ticks[1]);
  check(selected.length && equal(selected, t.selected), "PTS");
  for (const [[num, den], counts] of [[t.fps, t.frameCounts], [[t.sampleRate, 1], t.sampleCounts]]) {
    const bounds = points.map(x => ceil(x * BigInt(num), BigInt(den) * 1000000n));
    check(equal(bounds.slice(1).map((x, i) => x - bounds[i]), counts.map(BigInt)), "OUTPUT");
  }
}

function checkEdit({project: p, request: req, receipt, conflict, before, after}) {
  const [a, b] = p.clips, [cmd] = req.commands, {anchor} = p.overlays[0];
  check(p.timeUnit === "us", "UNIT");
  check(req.baseRevision === p.revision, "BASE");
  check(req.commands.length === 1 && cmd.op === "rippleDelete" && cmd.clipId === a.id &&
    cmd.fromSourceUs === a.inUs && a.inUs < cmd.toSourceUs && cmd.toSourceUs < a.outUs, "RANGE");
  check(anchor.clipId === b.id && b.inUs <= anchor.sourceUs && anchor.sourceUs < b.outUs, "ANCHOR");
  const positions = start => [b.outUs, anchor.sourceUs].map(x => start + (x - b.inUs));
  const shift = cmd.toSourceUs - cmd.fromSourceUs;
  check(equal(positions(b.startUs), before) && equal(positions(b.startUs - shift), after), "POSITION");
  check(equal(receipt, {
    projectId: p.projectId, revision: "r2", parentId: p.revision, groupId: req.groupId,
    clipMap: {[a.id]: [a.id], [b.id]: [b.id]}, orphanIds: [],
    invalidated: {oldUs: [[0, before[0]]], newUs: [[0, after[0]]]},
    preview: {revision: "r2", state: "pending"}
  }), "RECEIPT");
  check(conflict.code === "REVISION_CONFLICT" && conflict.currentRevision === receipt.revision &&
    equal(conflict.conflictIds, [a.id]) && conflict.retryable === false, "CONFLICT");
}

function checkImport({complete, invalid, ready, unavailable, retry, latest, recovered, events, accepted}) {
  check(equal(complete, {status: 202, body: {
    uploadId: invalid.uploadId, state: "uploaded", jobId: invalid.jobId
  }}), "COMPLETE");
  for (const [j, code, allowed] of [[invalid, "INVALID_MEDIA", false], [unavailable, "PROBE_UNAVAILABLE", true]]) {
    check(j.state === "failed" && j.stage === "probe" && j.uploadState === "probe_failed" &&
      !("assetId" in j) && j.error.code === code && j.error.retryable === allowed &&
      j.error.message && j.error.requestId, "FAILURE");
  }
  for (const j of [ready, recovered]) {
    check(j.state === "succeeded" && j.stage === "probe" && j.uploadState === "ready" &&
      typeof j.assetId === "string" && j.assetId && !("error" in j), "READY");
  }
  check(retry.status === 202 && retry.body.jobId !== unavailable.jobId &&
    latest.jobId === retry.body.jobId && latest.jobId === recovered.jobId &&
    latest.uploadId === unavailable.uploadId && latest.uploadId === recovered.uploadId, "RETRY");
  let seq = -1;
  const indices = [];
  events.forEach((event, index) => {
    if (event.jobId !== latest.jobId || event.seq <= seq) return;
    indices.push(index);
    seq = event.seq;
  });
  check(equal(indices, accepted) && seq === recovered.seq, "EVENTS");
}

function checkVerification(imports, v) {
  for (const name of ["pending", "running", "succeeded", "failed", "replacement"]) {
    const body = v[name];
    const source = name === "replacement" ? imports.recovered : imports.ready;
    const state = name === "replacement" ? "succeeded" : name;
    check(body.assetId === source.assetId && body.stage === "verify" &&
      body.state === state && body.usable === (state === "succeeded"), "VERIFY");
    if (state === "failed") {
      check(body.error?.code === "DECODE_FAILED" && body.error.retryable === false &&
        body.error.message && body.error.requestId, "VERIFY");
    } else check(!("error" in body), "VERIFY");
  }
  for (const {current, events, allowed} of v.scenarios) {
    const assetId = imports[current].assetId;
    const history = [false];
    for (const event of events) {
      const body = v[event];
      history.push(body.assetId !== assetId ? history.at(-1) :
        body.stage === "verify" && body.state === "succeeded" &&
        body.usable === true && !("error" in body));
    }
    check(equal(history, allowed), "GATE");
  }
}

function validate(data) {
  function visit(x, key = "") {
    if (Array.isArray(x)) x.forEach(v => visit(v, key));
    else if (x && typeof x === "object") Object.entries(x).forEach(([k, v]) => visit(v, k));
    else if (key.endsWith("Us")) check(Number.isSafeInteger(x) && x >= 0, "US");
  }
  visit(data);
  checkEdit(data.edit);
  checkTime(data.time);
  checkImport(data.import);
  checkVerification(data.import, data.verification);
}

const read = name => JSON.parse(readFileSync(new URL(name, import.meta.url), "utf8"));
function run(base, rejects, checker) {
  const cases = read(rejects);
  checker(base);
  for (const [path, value, reason] of cases) {
    const data = structuredClone(base), keys = path.split(".");
    const last = keys.pop();
    keys.reduce((obj, key) => obj[key], data)[last] = value;
    assert.throws(() => checker(data), {message: reason}, path);
  }
  console.log("Node:", rejects, "positive accepted,", cases.length, "rejected as expected");
}
run(read("m1.json"), "reject.json", validate);
const e01 = read("e01.json");
run(e01, "e01-reject.json", checkE01);
run(read("recovery.json"), "recovery-reject.json", trace => checkRecovery(trace, e01));
const captions = read("captions.json");
run(captions, "captions-reject.json", sample => checkCaptions(sample, e01));
const history = read("caption-history.json");
run({...history, e01, captions}, "caption-history-reject.json",
  data => checkCaptionHistory(data, data.e01, data.captions));
run(read("caption-trial.json"), "caption-trial-reject.json",
  data => checkCaptionTrial(data, e01, captions, history));
