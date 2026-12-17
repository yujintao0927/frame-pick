import {createHash} from "node:crypto";
import {readFileSync} from "node:fs";
import {isDeepStrictEqual} from "node:util";

const digest = value => createHash("sha256").update(value).digest("hex");
function check(ok, reason) {
  if (!ok) throw new Error(reason);
}
function same(actual, expected, reason) {
  check(isDeepStrictEqual(actual, expected), reason);
}

export function checkE01(data) {
  const order = [..."ajgdhi"], d = data.decision;
  const sources = readFileSync(new URL("../eval/inputs.jsonl", import.meta.url), "utf8")
    .split(/\r?\n/).filter(line => line && JSON.parse(line).id === "E01");
  check(sources.length === 1 && d.metadata.inputDigest === digest(sources[0]), "B1");
  check(d.id === "E01" && d.metadata.method === "B1", "B1");
  same([d.order, d.drop, d.review], [order, [..."cbef"], []], "B1");
  const clips = order.map((id, i) => ({id, assetId:id, inUs:0, outUs:2000000, startUs:i*2000000}));
  const project = {schemaVersion:1, projectId:"synthetic-E01", revision:"r1", timeUnit:"us", clips, overlays:[]};
  same(data.project, project, "PROJECT");
  const bindings = new Map(data.bindings.map(b => [b.sourceId, b]));
  const imports = new Map(data.imports.map(b => [b.assetId, b]));
  check(data.bindings.length === 10 && data.imports.length === 10 && imports.size === 10 &&
    new Set(data.bindings.map(b => b.assetId)).size === 10, "BINDING");
  for (const id of "abcdefghij") {
    const b = bindings.get(id);
    check(b?.assetId && b.digestRef === digest(id), "BINDING");
    same(imports.get(b.assetId), {...b, durationUs:2000000}, "BINDING");
  }
  const ids = order.map(k => bindings.get(k).assetId);
  same(data.resolvedClips, clips.map((c, i) => ({...c, assetId:ids[i]})), "RESOLVE");
  const cmd = {op:"rippleDelete", clipId:"a", fromSourceUs:0, toSourceUs:1000000};
  same(data.edit, {baseRevision:project.revision, groupId:"e01-cut", commands:[cmd]}, "EDIT");
  const removed = cmd.toSourceUs - cmd.fromSourceUs;
  const edited = clips.map(c => c.id === cmd.clipId ? {...c, inUs:cmd.toSourceUs} :
    {...c, startUs:c.startUs - removed});
  const last = edited.at(-1), durationUs = last.startUs + last.outUs - last.inUs;
  same(data.editedProject, {...project, revision:"r2", clips:edited}, "REVISION");
  same(data.receipt, {
    projectId:project.projectId, revision:"r2", parentId:project.revision, groupId:data.edit.groupId,
    clipMap:Object.fromEntries(order.map(k => [k, [k]])), orphanIds:[],
    invalidated:{oldUs:[[0,durationUs+removed]], newUs:[[0,durationUs]]},
    preview:{revision:"r2", state:"pending"}
  }, "RECEIPT");

  same(data.saved.map(s => s.assetId), ids, "REFERENCES");
  same(data.current.map(s => s.assetId).sort(), [...ids].sort(), "REFERENCES");
  for (const s of data.saved) {
    check([s.permissionVersion, s.verificationEpoch].every(n => Number.isSafeInteger(n) && n > 0), "ACCESS");
    const row = data.current.find(r => r.assetId === s.assetId);
    same(row, {...s, canRead:true, canRender:true, verification:{
      assetId:s.assetId, stage:"verify", state:"succeeded", usable:true
    }}, "ACCESS");
  }

  const base = {protocol:1, jobId:"job2", epoch:3, attempt:2, revision:"r2", planId:"plan2",
    profileRef:"synthetic-180p25", limits:{timeoutSec:30, outputBytes:10000000}};
  const {inputs} = data.render;
  same(data.render, {...base, stage:"render", inputs}, "REQUEST");
  check(inputs.length === edited.length, "INPUTS");
  inputs.forEach((item, i) => {
    const {inUs, outUs} = edited[i], assetId = ids[i];
    const expected = {assetId, ref:"in"+i+".mov", digestRef:imports.get(assetId).digestRef};
    if (inUs || "inUs" in item || "outUs" in item) Object.assign(expected, {inUs, outUs});
    same(item, expected, "INPUTS");
  });
  const digestRef = digest("rendered");
  const result = {type:"result", jobId:base.jobId, epoch:base.epoch, engineVersion:"synthetic-2",
    warnings:[], durationUs, digestRef};
  same(data.renderResult, {...result, stage:"render", assetIds:ids, outputRef:"video.mp4"}, "RESULT");
  same(data.verify, {...base, stage:"verify", durationUs,
    inputs:[{assetId:"rendered", ref:data.renderResult.outputRef, digestRef}]}, "VERIFY_REQUEST");
  same(data.verifyResult, {...result, stage:"verify", assetIds:["rendered"],
    frames:Math.ceil(durationUs*25/1e6), samples:Math.ceil(durationUs*48000/1e6)}, "VERIFY_RESULT");

  const {view} = data;
  check(view.revision === base.revision && view.jobId === base.jobId, "STALE");
  const accepted = [];
  let seq = view.seq;
  data.events.forEach((event, i) => {
    if (event.revision !== view.revision || event.jobId !== view.jobId ||
        !Number.isSafeInteger(event.seq) || event.seq <= seq) return;
    accepted.push(i);
    seq = event.seq;
  });
  same(data.accepted, accepted, "STALE");
  for (const {requested, actual, display} of data.artifacts) {
    same(display, view.revision === requested && requested === actual, "ARTIFACT");
  }
}
