"""In-process editor events on the public synthetic E02/E03 inputs."""
import unittest
from copy import deepcopy

import director
from editor_probe import HEADS
from session_probe import Session


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.rows = director.read_inputs(director.INPUT)
        self.head = deepcopy(HEADS["E03"])
        self.s = Session(self.rows, self.head, "E03")

    def test_withdraw_reselect_and_late_delivery(self):
        s = self.s
        first = s.action("review:a+b", "select", "a")
        s.finish(s.start(first))
        old = s.action("review:a+b", "select", "a")
        late = s.start(old)
        s.finish(s.start(s.action("review:a+b", "withdraw")))
        self.assertEqual(s.snapshot()["after"]["review"], [["a", "b"]])
        for stale in (first, old):
            with self.assertRaisesRegex(ValueError, "staleAction"):
                s.start(stale)
        current = s.start(s.action("review:a+b", "select", "b"))
        saved = s.finish(current)
        self.assertEqual(saved["after"], dict(order=["b"], drop=["a"], review=[]))
        for ticket in (late, current):
            with self.assertRaisesRegex(ValueError, "staleResult"):
                s.finish(ticket)
        self.assertEqual(s.snapshot(), saved)
        saved["after"]["order"].clear()
        self.assertEqual(s.snapshot()["after"]["order"], ["b"])

    def test_interleaved_latest_only_and_session_isolation(self):
        s = self.s
        a = s.action("review:a+b", "select", "a")
        b = s.action("review:a+b", "select", "b")
        other = Session(self.rows, self.head, "E03")
        with self.assertRaisesRegex(ValueError, "staleAction"):
            other.start(a)
        old = s.start(a)
        latest = s.start(b)
        with self.assertRaisesRegex(ValueError, "staleResult"):
            s.finish(old)
        with self.assertRaisesRegex(ValueError, "staleResult"):
            other.finish(latest)
        self.assertEqual(s.finish(latest)["after"]["order"], ["b"])
        with self.assertRaisesRegex(ValueError, "staleAction"):
            s.start(b)

    def test_withdraw_blocks_queued_actions_before_delivery(self):
        s = self.s
        group = "review:a+b"
        s.finish(s.start(s.action(group, "select", "a")))
        queued = s.action(group, "keepAll")
        withdrawal = s.start(s.action(group, "withdraw"))
        with self.assertRaisesRegex(ValueError, "staleAction"):
            s.start(queued)
        self.assertEqual(s.finish(withdrawal)["pending"], [group])

    def test_cancel_first_inflight_selection(self):
        s = self.s
        group = "review:a+b"
        initial = s.snapshot()
        late = s.start(s.action(group, "select", "a"))
        self.assertEqual(s.finish(s.start(s.action(group, "withdraw"))), initial)
        with self.assertRaisesRegex(ValueError, "staleResult"):
            s.finish(late)

    def test_failed_newer_request_does_not_revive_older_result(self):
        s = Session(self.rows, deepcopy(HEADS["E02"]), "E02")
        prior = s.finish(s.start(s.action("order:b+d", "keepAll")))
        late = s.start(s.action("order:a+d", "keepAll"))
        with self.assertRaisesRegex(ValueError, "conflictingLocalOrder"):
            s.start(s.action("order:a+d", "reorder"))
        with self.assertRaisesRegex(ValueError, "staleResult"):
            s.finish(late)
        self.assertEqual(s.snapshot(), prior)

    def test_shared_groups_recompute_and_conflict_is_atomic(self):
        s = Session(self.rows, deepcopy(HEADS["E02"]), "E02")
        ad, bd = "order:a+d", "order:b+d"
        s.finish(s.start(s.action(ad, "keepAll")))
        both = s.finish(s.start(s.action(bd, "reorder")))
        self.assertEqual(both["pending"], [])
        self.assertEqual(both["after"], dict(order=["a", "d", "b"], drop=["c"], review=[]))
        with self.assertRaisesRegex(ValueError, "overlappingLocalCases"):
            s.start(s.action(ad, "reorder"))
        self.assertEqual(s.snapshot(), both)
        remaining = s.finish(s.start(s.action(ad, "withdraw")))
        self.assertEqual(remaining["pending"], [ad])
        self.assertEqual(remaining["after"], both["after"])
        s.finish(s.start(s.action(bd, "keepAll")))
        prior = s.snapshot()
        with self.assertRaisesRegex(ValueError, "conflictingLocalOrder"):
            s.start(s.action(ad, "reorder"))
        self.assertEqual(s.snapshot(), prior)
        self.assertEqual(s.finish(s.start(s.action(bd, "withdraw")))["pending"], [ad, bd])

    def test_interleaved_groups_carry_forward_only_live_answers(self):
        s = Session(self.rows, deepcopy(HEADS["E02"]), "E02")
        ad, bd = "order:a+d", "order:b+d"
        old = s.start(s.action(ad, "keepAll"))
        both = s.finish(s.start(s.action(bd, "reorder")))
        self.assertEqual(both["pending"], [])
        withdrawal = s.start(s.action(ad, "withdraw"))
        latest = s.finish(s.start(s.action(bd, "keepAll")))
        self.assertEqual(latest["pending"], [ad])
        self.assertEqual(latest["after"]["order"], ["a", "b", "d"])
        for ticket in (old, withdrawal):
            with self.assertRaisesRegex(ValueError, "staleResult"):
                s.finish(ticket)
        self.assertEqual(s.snapshot(), latest)

    def test_context_changes_before_delivery(self):
        for change, error in (("revision", "staleRevision"), ("transcript", "staleTranscript"),
                              ("input", "staleInput")):
            with self.subTest(change=change):
                head, rows = deepcopy(self.head), deepcopy(self.rows)
                s = Session(rows, head, "E03")
                prior = s.snapshot()
                ticket = s.start(s.action("review:a+b", "defer"))
                if change == "revision":
                    head["revision"] = "rev-8"
                elif change == "transcript":
                    head["bindings"]["b"]["transcriptRef"] = "new"
                else:
                    rows["E03"] = (*rows["E03"][:2], "new-digest")
                with self.assertRaisesRegex(ValueError, error):
                    s.finish(ticket)
                self.assertEqual(s.snapshot(), prior)
                with self.assertRaisesRegex(ValueError, "staleResult"):
                    s.finish(ticket)
