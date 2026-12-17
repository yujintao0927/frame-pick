import {createHash} from "node:crypto";
import {isDeepStrictEqual as equal} from "node:util";

function check(ok, reason) {
  if (!ok) throw new Error(reason);
}

const isDigest = value => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);

// These plans have ASCII keys. Preserve array order and the original Unicode text.
function planDigest(plan) {
  const json = JSON.stringify(plan, (_, value) => {
    if (!value || typeof value !== "object" || Array.isArray(value)) return value;
    return Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]]));
  });
  return createHash("sha256").update(json, "utf8").digest("hex");
}

export function checkCaptionTrial(data, e01, captions, history) {
  const {base, profile, runs, view, arrivals} = data;
  check(data.projectId === e01.editedProject.projectId && data.simulated === true &&
    data.reviewOnly === true && Array.isArray(runs) && runs.length === 3, "SCOPE");
  check(isDigest(base?.sha256) && equal(base, {
    artifactId:"clean-r2", revision:"r2", frames:275, samples:528000,
    sha256:base.sha256, pcmSHA256:captions.pcmSHA256["r2-regular"]
  }), "BASE");
  check(isDigest(profile?.fontSHA256) && equal(profile, {
    profileRef:"mock-footer-180p25-v1", engineVersion:"37eabea", mode:"export", width:320,
    height:180, fps:25, styleRef:"mock-footer-v1", fontSHA256:profile.fontSHA256, fontPx:15, crf:16
  }), "PROFILE");

  const {profileRef} = profile;
  const cues = captions.plans["r2-regular"].visible;
  const observedFrames = Object.fromEntries(cues.map(({id, frames}) => [id, frames]));
  for (const [i, target] of history.renders.entries()) {
    const row = runs[i];
    const {revision, baseVideoRevision, mediaCase} = target;
    const jobId = "trial-" + revision;
    check(row?.revision === revision && row.baseVideoRevision === baseVideoRevision &&
      row.mediaCase === mediaCase && row.jobId === jobId && row.profileRef === profileRef, "BINDING");

    const project = revision === base.revision ? e01.editedProject : history[revision];
    const references = captions.references.map(c => c.id === "pdf" && project.caption ? project.caption : c);
    check(row.displayText === target.displayText && row.lines &&
      equal(Object.keys(row.lines).sort(), Object.keys(observedFrames).sort()), "TEXT");
    const visible = cues.map(cue => {
      const lines = row.lines[cue.id];
      const reference = references.find(c => c.id === cue.id);
      check(Array.isArray(lines) && lines.length && lines.every(line => typeof line === "string" && line.length) &&
        lines.join("") === reference.displayText, "TEXT");
      return {...cue, lines};
    });
    check(equal(row.observedFrames, observedFrames), "FRAMES");
    check(row.pcmSHA256 === base.pcmSHA256, "AUDIO");
    const planId = planDigest({project, base, profile, words:captions.words, references, visible});
    check(row.planId === planId, "PLAN");

    const {seq, sha256} = row.result ?? {};
    check(Number.isSafeInteger(seq) && seq > 0 && isDigest(sha256) && sha256 !== base.sha256 &&
      equal(row.result, {jobId, revision, baseRevision:revision, planId, profileRef, seq,
        state:"succeeded", stage:"verify", artifactId:jobId, sha256}), "RESULT");
    check(equal(row.download, {artifactId:jobId, "X-Revision":revision, ETag:'"'+sha256+'"', sha256}), "DOWNLOAD");
  }

  check([0,2].every(i => runs[i].result.sha256 !== runs[1].result.sha256), "CONTENT");
  check(equal(view, {revision:"r4", jobId:"trial-r4", seq:2}) && equal(arrivals, [1,2,0,2]), "CURSOR");
  const accepted = [];
  let seq = view.seq;
  arrivals.forEach((index, position) => {
    const result = runs[index].result;
    if (result.revision !== view.revision || result.jobId !== view.jobId || result.seq <= seq) return;
    accepted.push(position);
    seq = result.seq;
  });
  check(equal(accepted, [1]) && equal(data.accepted, accepted), "CURSOR");
}
