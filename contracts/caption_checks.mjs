import {isDeepStrictEqual as equal} from "node:util";

function check(ok, reason) {
  if (!ok) throw new Error(reason);
}

function projectCues({clips}, {words, references}, cross) {
  const index = new Map();
  for (const w of words) {
    const {begin, end, transcriptRef, id} = w;
    const key = JSON.stringify([transcriptRef, id]);
    check(!index.has(key) && Number.isSafeInteger(begin) && Number.isSafeInteger(end) &&
      begin >= 0 && begin < end && end <= 2000000, "WORD");
    index.set(key, w);
  }
  const visible = [], orphanIds = [], cutWords = [], wordProjections = [];
  check(new Set(references.map(c => c.id)).size === references.length, "ANCHOR");
  for (const {id, clipId, transcriptRef, wordIds, displayText} of references) {
    const clip = clips.find(c => c.id === clipId);
    check(clip, "ANCHOR");
    const suffix = cross && clip.assetId === "a" ? "-cross" : "";
    check(transcriptRef === "mock-" + clip.assetId + suffix, "ANCHOR");
    const group = wordIds.map(k => index.get(JSON.stringify([transcriptRef, k])));
    check(group.length && group.every((w, i) => w && (!i || group[i-1].end <= w.begin)), "ANCHOR");
    check(group.map(w => w.text).join("") === displayText, "RAW");
    const {inUs, outUs, startUs} = clip;
    const spans = group.map(({begin, end, id:wordId}) => {
      const cut = [inUs, outUs].some(t => begin < t && t < end);
      if (cut) cutWords.push(wordId);
      const projectUs = begin < inUs || begin >= outUs ? null :
        [begin, Math.min(end, outUs)].map(t => startUs + (t - inUs));
      if (cross ? ["sent", "cv"].includes(wordId) : wordId === "file") {
        wordProjections.push({clipId, transcriptRef, wordId, projectUs, cut});
      }
      return projectUs;
    });
    if (spans.includes(null)) {
      orphanIds.push(id);
      continue;
    }
    const projectUs = [spans[0][0], spans.at(-1)[1]];
    const frames = projectUs.map(us => Math.ceil(us * 25 / 1000000));
    check(frames[0] < frames[1] && (visible.at(-1)?.frames[1] ?? 0) <= frames[0], "PROJECTION");
    visible.push({id, projectUs, frames});
  }
  return {visible, orphanIds, cutWords, wordProjections};
}

export function checkCaptions(sample, {project, editedProject}) {
  const {projectId, simulated, reviewOnly, plans, correction, corrected, otherInstance, pcmSHA256} = sample;
  check(projectId === editedProject.projectId && simulated === true && reviewOnly === true, "SCOPE");
  for (const p of [project, editedProject]) {
    check(equal(plans[p.revision + "-regular"], projectCues(p, sample, false)), "PROJECTION");
  }
  check(equal(plans["r2-cross"], projectCues(editedProject, sample.cross, true)), "PROJECTION");

  const cue = sample.references.find(c => c.id === "pdf");
  const clip = editedProject.clips.find(c => c.id === cue.clipId);
  const word = sample.words.find(w => w.transcriptRef === cue.transcriptRef && w.id === "file");
  const anchor = {captionId:cue.id, clipId:clip.id, transcriptRef:cue.transcriptRef, wordIds:cue.wordIds};
  const {baseRevision, groupId, commands, ...extra} = correction;
  check(!Object.keys(extra).length && typeof groupId === "string" && groupId.trim() &&
    commands.length === 1, "DISPLAY_ONLY");
  const [cmd] = commands;
  check(baseRevision === editedProject.revision && Object.entries(anchor).every(([k,v]) => equal(cmd[k],v)),
    "STALE_CAPTION");
  check(otherInstance.assetId === clip.assetId && otherInstance.clipId !== clip.id &&
    otherInstance.acceptsCorrection === (cmd.clipId === otherInstance.clipId), "STALE_CAPTION");
  const displayText = cue.displayText.replace("文牛", "文件");
  check(word.text === "文牛" && displayText !== cue.displayText, "RAW");
  check(equal(cmd, {...anchor, op:"correctCaption", displayText}), "DISPLAY_ONLY");
  check(equal(corrected, {baseRevision, reference:{...cue, displayText}, clip, word}), "DISPLAY_ONLY");
  check(/^[0-9a-f]{64}$/.test(pcmSHA256["r2-regular"]) &&
    pcmSHA256["r2-regular"] === pcmSHA256["r2-corrected"], "AUDIO");
}
