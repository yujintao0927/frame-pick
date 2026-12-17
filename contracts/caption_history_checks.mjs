import {isDeepStrictEqual as equal} from "node:util";

function check(ok, reason) {
  if (!ok) throw new Error(reason);
}

// Replay only the synthetic save/undo scenario. Replayed receipts never advance head.
function replay(data, initial, pdf) {
  const actions = [
    ["save-pdf", "save"], ["save-pdf", "save"], ["save-pdf", "undo"], ["tab-b", "save"],
    ["undo-pdf", "undo"], ["undo-pdf", "undo"], ["save-pdf", "save"], ["tab-c", "undo"]
  ];
  const history = new Map(initial.map(p => [p.revision, p]));
  const saved = new Map();
  let head = initial.at(-1).revision;
  check(Array.isArray(data.edits) && data.edits.length === actions.length, "TRACE");
  for (const [i, [key, body]] of actions.entries()) {
    const request = data[body], prior = saved.get(key);
    let response;
    if (prior) {
      response = equal(prior.request, request) ? prior.response : {status:409, code:"KEY_CONFLICT"};
    } else if (request.baseRevision !== head) {
      response = {status:409, code:"REVISION_CONFLICT", currentRevision:head};
    } else {
      const receipt = body + "Receipt";
      const previous = history.get(head);
      const caption = {...(previous.caption ?? pdf), displayText:request.commands[0].displayText};
      head = data[receipt].revision;
      history.set(head, {...previous, revision:head, caption});
      response = {status:200, receipt};
      saved.set(key, {request, response});
    }
    check(equal(data.edits[i], {key, body, ...response, head}), "TRACE");
  }
  return {history, head};
}

export function checkCaptionHistory(data, e01, captions) {
  const {project, editedProject} = e01;
  const {projectId, clips, revision:baseVideoRevision} = editedProject;
  check(data.projectId === projectId && captions.projectId === projectId && data.simulated === true &&
    data.reviewOnly === true && baseVideoRevision === "r2" && !("caption" in editedProject), "SCOPE");

  const pdf = captions.references.find(c => c.id === "pdf");
  const matches = clips.filter(c => c.id === "h");
  const [clip] = matches;
  check(matches.length === 1 && clip.assetId === "h" && pdf?.clipId === clip.id &&
    pdf.transcriptRef === "mock-h" && equal(pdf.wordIds, ["check","format","file","open"]), "ANCHOR");
  let boundary = clip.inUs, raw = "";
  for (const id of pdf.wordIds) {
    const words = captions.words.filter(w => w.transcriptRef === pdf.transcriptRef && w.id === id);
    const [word] = words;
    check(words.length === 1 && boundary <= word.begin && word.begin < word.end &&
      word.end <= clip.outUs, "ANCHOR");
    boundary = word.end;
    raw += word.text;
  }
  check(raw === pdf.displayText, "ANCHOR");
  const plan = captions.plans["r2-regular"];
  check(!plan.orphanIds.includes(pdf.id) && !pdf.wordIds.some(id => plan.cutWords.includes(id)), "ANCHOR");
  const {projectUs, frames} = plan.visible.find(c => c.id === pdf.id);
  const anchor = {captionId:pdf.id, clipId:pdf.clipId, transcriptRef:pdf.transcriptRef, wordIds:pdf.wordIds};
  const undo = {baseRevision:"r3", groupId:"undo-mock-pdf",
    commands:[{...captions.correction.commands[0], displayText:pdf.displayText}]};
  const clipMap = Object.fromEntries(clips.map(c => [c.id, [c.id]]));
  for (const [name, expected, revision] of [["save", captions.correction, "r3"], ["undo", undo, "r4"]]) {
    const request = data[name];
    check(Array.isArray(request?.commands) && request.commands.length === 1, "COMMAND");
    check(Object.entries(anchor).every(([k, v]) => equal(request.commands[0]?.[k], v)), "ANCHOR");
    check(equal(request, expected), "COMMAND");
    check(equal(data[name + "Receipt"], {
      projectId, revision, parentId:expected.baseRevision, groupId:expected.groupId, clipMap, orphanIds:[],
      invalidated:{oldUs:[projectUs], newUs:[projectUs]}, preview:{revision, state:"pending"}
    }), "RECEIPT");
  }

  const {history, head} = replay(data, [project, editedProject], pdf);
  check(equal(data.history, [...history.keys()]) && equal(data.r3, history.get("r3")) &&
    equal(data.r4, history.get("r4")), "HISTORY");
  const renders = [...history.values()].slice(1).map(({revision, caption:{displayText} = pdf}) => ({
    revision, baseVideoRevision, mediaCase:displayText === pdf.displayText ? "r2-regular" : "r2-corrected",
    displayText, frames, showOnHead:revision === head
  }));
  check(equal(data.renders, renders), "RENDER");
  check(equal(data.exports, ["r3", "r4"].map(baseRevision => ({
    body:{kind:"export", baseRevision}, status:422, code:"INVALID_EXPORT"
  }))), "EXPORT");
}
