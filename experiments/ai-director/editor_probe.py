"""Read-only editor mapping example. All editor identities below are invented."""
import json
import sys
from copy import deepcopy

import director
import manual
import review


# Explicit fixture bindings, not E01 snapshots or a proposed wire format.
HEADS = {
    "E03": dict(projectId="demo-count", revision="rev-7", bindings={
        "a": dict(assetId="asset-42", clipId=None, transcriptRef="mock-31"),
        "b": dict(assetId="asset-53", clipId=None, transcriptRef="mock-32"),
    }),
    "E02": dict(projectId="demo-order", revision="rev-8", bindings={
        "a": dict(assetId="asset-12", clipId="clip-17", transcriptRef="mock-41"),
        "b": dict(assetId="asset-19", clipId="clip-25", transcriptRef="mock-42"),
        "d": dict(assetId="asset-23", clipId="clip-91", transcriptRef="mock-43"),
    }),
}


def prepare(rows, head, key, case_id, choice):
    state = manual.build_state(rows, key)
    case = next(c for c in state["cases"] if c["caseId"] == case_id)
    # The first select alternative is a scripted example, never a fact judgment.
    answer = next(a for a in manual.alternatives(state, case) if a["choice"] == choice)
    return dict(inputId=key, projectId=head["projectId"], baseRevision=head["revision"],
                bindings=deepcopy(head["bindings"]), answer=answer)


def check_context(current, proposal):
    if proposal["projectId"] != current["projectId"]:
        raise ValueError("wrongProject")
    if proposal["baseRevision"] != current["revision"]:
        raise ValueError("staleRevision")
    bindings = proposal["bindings"]
    for key, saved in bindings.items():
        live = current["bindings"].get(key)
        if not live or not saved.get("transcriptRef") or saved["transcriptRef"] != live.get("transcriptRef"):
            raise ValueError("staleTranscript")
    if bindings != current["bindings"]:
        raise ValueError("staleBinding")


def preview(rows, current, proposal):
    check_context(current, proposal)
    bindings = proposal["bindings"]
    answer = proposal["answer"]
    state = manual.build_state(rows, proposal["inputId"])
    result = manual.apply(state, [answer])
    case = next(c for c in state["cases"] if c["groupDigest"] == answer["groupDigest"])
    sources = [dict(ref=ref, text=review.resolve_ref(rows, ref), **bindings[ref["segmentId"]])
               for ref in case["refs"]]
    clips = [bindings[key]["clipId"] for key in result["after"]["order"]]
    return dict(proposal=proposal, sources=sources, before=state["before"],
                clipOrder=clips if None not in clips else None, **result)


def example(rows):
    manual.check_frozen()
    examples = []
    for key, case, choice in (("E03", "review:a+b", "select"),
                              ("E03", "review:a+b", "defer"),
                              ("E02", "order:a+d", "reorder")):
        head = HEADS[key]
        proposal = prepare(rows, head, key, case, choice)
        examples.append(preview(rows, head, proposal))

    # Keep input text, answer and clip identities identical in both negative controls.
    edited = dict(HEADS["E02"], revision="rev-9")
    replaced = deepcopy(HEADS["E02"])
    replaced["bindings"]["d"]["transcriptRef"] = "mock-44"
    rejections = []
    for current, expected in ((edited, "staleRevision"), (replaced, "staleTranscript")):
        try:
            preview(rows, current, examples[-1]["proposal"])
        except ValueError as exc:
            if str(exc) != expected:
                raise
            rejections.append(str(exc))
        else:
            raise AssertionError("stale proposal accepted")
    return dict(simulated=True, reviewOnly=True, written=False,
                examples=examples, rejections=rejections)


if __name__ == "__main__":
    report = example(director.read_inputs(director.INPUT))
    sys.stdout.buffer.write((json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode())
