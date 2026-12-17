"""Single-process example of delayed editor callbacks, without storage or IO services."""
import json
from copy import deepcopy
from typing import NamedTuple

import director
import manual
from editor_probe import HEADS, check_context


class _Preview(NamedTuple):
    ticket: object
    answers: dict
    result: dict


class Session:
    def __init__(self, rows, head, key):
        self._rows, self._head, self._key = rows, head, key
        self._context = dict(projectId=head["projectId"], baseRevision=head["revision"],
                             bindings=deepcopy(head["bindings"]))
        self._state = manual.build_state(rows, key)
        self._answers = {}
        self._result = manual.apply(self._state, [])
        self._actions = {}
        self._pending = None

    def _check(self):
        check_context(self._head, self._context)
        if self._key not in self._rows or self._rows[self._key][2] != self._state["inputDigest"]:
            raise ValueError("staleInput")

    def snapshot(self):
        return deepcopy(self._result)

    def _live_answers(self):
        return self._pending.answers if self._pending else self._answers

    def anchors(self):
        """Return surviving original references in preview order, never new insertions."""
        self._check()
        result = self._pending.result if self._pending else self._result
        original = self._state["before"]["order"]
        return [deepcopy(self._state["sources"][key]["ref"])
                for key in result["after"]["order"] if key in original]

    def action(self, case_id, choice, segment=None, *, after_ref=None):
        """Bind a displayed option to this session and its current committed draft."""
        self._check()
        case = next((c for c in self._state["cases"] if c["caseId"] == case_id), None)
        if case is None:
            raise ValueError("unknownCase")
        digest = case["groupDigest"]
        if choice == "withdraw" and segment is None and digest in self._live_answers():
            answer = None
        else:
            answer = next((a for a in manual.alternatives(self._state, case)
                           if a["choice"] == choice and
                           (a["keepRefs"][0]["segmentId"] if choice == "select" else None) == segment), None)
            if answer is None:
                raise ValueError("invalidChoice")
        if answer and answer["confirmed"] and case["location"] == "review" and self._state["before"]["order"]:
            # The batch demo suggests the last slot. A session needs an explicit choice.
            if after_ref not in self.anchors():
                raise ValueError("invalidAnchor")
            answer["afterRef"] = deepcopy(after_ref)
        elif after_ref is not None:
            raise ValueError("invalidAnchor")
        token = object()
        self._actions[token] = (digest, answer)
        return token

    def start(self, token):
        """Calculate privately. A newer intent supersedes any undelivered result."""
        if token not in self._actions:
            raise ValueError("staleAction")
        digest, answer = self._actions.pop(token)
        answers = self._live_answers().copy()
        self._pending = None
        self._check()
        if answer is None:
            # Invalidate queued controls immediately, including during delivery.
            self._actions.clear()
            answers.pop(digest, None)
        else:
            answers[digest] = answer
        result = manual.apply(self._state, list(answers.values()))
        ticket = object()
        self._pending = _Preview(ticket, answers, result)
        return ticket

    def finish(self, ticket):
        """Deliver exactly the latest calculation, never a caller-supplied plan."""
        if self._pending is None or self._pending.ticket is not ticket:
            raise ValueError("staleResult")
        _, answers, result = self._pending
        self._pending = None
        self._check()
        self._answers, self._result = answers, result
        self._actions.clear()
        return self.snapshot()


def example(rows):
    manual.check_frozen()
    session = Session(rows, HEADS["E03"], "E03")
    group = "review:a+b"
    first = session.finish(session.start(session.action(group, "select", "a")))
    old = session.action(group, "select", "a")
    late = session.start(session.action(group, "keepAll"))
    withdrawn = session.finish(session.start(session.action(group, "withdraw")))
    selected = session.finish(session.start(session.action(group, "select", "b")))
    rejected = []
    for callback, token in ((session.start, old), (session.finish, late)):
        try:
            callback(token)
        except ValueError as exc:
            rejected.append(str(exc))
    if rejected != ["staleAction", "staleResult"] or session.snapshot() != selected:
        raise AssertionError("stale event changed the draft")
    return dict(simulated=True, written=False, first=first, withdrawn=withdrawn,
                selected=selected, rejected=rejected)


if __name__ == "__main__":
    print(json.dumps(example(director.read_inputs(director.INPUT)), indent=2))
