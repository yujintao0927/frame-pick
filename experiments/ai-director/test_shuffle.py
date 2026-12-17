import itertools
import unittest

import director


class ShuffleChecks(unittest.TestCase):
    def test_order_changes_meaning_before_guard(self):
        import shuffle
        texts = {"x": "第一步，允许远程办公……", "y": "第一步，允许远程办公。",
                 "z": "第一步，允许远程办公吗？不允许。"}
        choices = set()
        for ids in itertools.permutations(texts):
            segments = {k: texts[k] for k in ids}
            baseline, reasons = director.rules(segments, "")
            choices.add(frozenset(baseline["order"]))
            events = shuffle.observe(segments, baseline, baseline)
            self.assertEqual("polarityOne" in events, len(baseline["order"]) == 1)
            plan, flags = shuffle.guard(segments, "", baseline, reasons)
            self.assertEqual(plan["review"], [list(ids)])
            self.assertFalse(plan["order"] or plan["drop"])
            self.assertIn("polarity", flags)
        self.assertEqual(choices, {frozenset("z"), frozenset("yz")})

    def test_list_is_not_an_equivalent_retake(self):
        import shuffle
        data = {"one":"第一步，联系员工家属。", "two":"第一步，联系员工、家属。"}
        before, reasons = director.rules(data, "")
        after, _ = director.rules(dict(reversed(data.items())), "")
        self.assertEqual(shuffle.change(data, before, after), "selection")
        guarded, _ = shuffle.guard(data, "", before, reasons)
        self.assertEqual(guarded["review"], [["one","two"]])

    def test_internal_punctuation_survives_word_order_changes(self):
        import shuffle
        data = {"one":"第一步，列出员工家属。", "two":"第一步，把员工、家属列出。"}
        plan, _ = shuffle.guard(data, "", *director.rules(data, ""))
        self.assertEqual(plan["review"], [["one","two"]])

    def test_stable_loss_is_measured(self):
        import shuffle
        data = {"n": "补充第三步，填错后别点重新来。", "p":"第三步，提交申请。"}
        base, why = director.rules(data, "")
        self.assertEqual(base["drop"], ["n"])
        risk = shuffle.observe(data, base, base)
        self.assertIn("supplementDrop", risk)
        self.assertIn("negativeDrop", risk)
        plan, _ = shuffle.guard(data, "", base, why)
        self.assertEqual(plan, dict(order=["p"], drop=[], review=[["n"]]))
        self.assertNotIn("supplementDrop", shuffle.observe(data, plan, plan))

    def test_fact_and_correction(self):
        import shuffle
        for a, b in [("本期收到八份……等我一下。", "本期收到九份！"),
                     ("一共是十封。", "刚才数字说错了，实际是十五封。"),
                     ("一共是三人。", "刚才数字说错了，实际是五人。")]:
            for pair in ((a,b), (b,a)):
                data = dict(zip(("late","early"), pair))
                plan, _ = shuffle.guard(data, "不同岗位分别讲。", *director.rules(data, "不同岗位分别讲。"))
                self.assertEqual(plan["review"], [["late", "early"]])
        data = {"last":"去年收到八份。", "this":"今年收到九份。"}
        self.assertFalse(shuffle.guard(data, "", *director.rules(data, ""))[0]["review"])
        separate = dict(order=["this"], drop=["last"], review=[])
        self.assertNotIn("factOne", shuffle.observe(data, separate, separate))

    def test_separate_reviews_do_not_resolve_a_pair(self):
        import shuffle
        data = {"x":"去年收到八份。", "y":"去年收到九份。"}
        separate = dict(order=[], drop=[], review=[["x"],["y"]])
        self.assertNotIn("factHeld", shuffle.observe(data, separate, separate))

    def test_same_quantity_is_not_a_disagreement(self):
        import shuffle
        data = {"old":"共填一张表和一份简历……这句说反了。", "new":"只用交一份简历。"}
        base, reasons = director.rules(data, "")
        self.assertNotIn("factOne", shuffle.observe(data, base, base))
        self.assertEqual(shuffle.guard(data, "", base, reasons)[0], base)

    def test_dependent_negative_before_its_context(self):
        import shuffle
        for original, reply in [("我不推荐裸辞。", "真的，不推荐。"),
                                ("有人说，练两次够了。", "我不同意，要看实际效果。")]:
            for seq, held in [((original, reply), False), ((reply, original), True)]:
                data = dict(zip(("z","a"), seq))
                candidate, _ = shuffle.guard(data, "", *director.rules(data, ""))
                self.assertEqual(bool(candidate["review"]), held)

    def test_dependent_alternative_also_pauses(self):
        import shuffle
        data = {"a":"第一步，联系员工家属。","b":"第一步，联系员工、家属。",
                "c":"第一步，联系员工家属。","extra":"下期再见。"}
        plan, _ = shuffle.guard(data, "", *director.rules(data, ""))
        self.assertEqual(plan, dict(order=["extra"], drop=[], review=[["a","b","c"]]))

    def test_no_arbitrary_id_preference(self):
        import shuffle
        data = {"z":"第二步，写清自己做了什么。", "a":"第二步，把自己做的事情写清楚。",
                "m":"补充第二步，涉及团队成果要说清个人贡献。"}
        brief = "按顺序。"
        before, _ = shuffle.guard(data, brief, *director.rules(data, brief))
        rev = dict(reversed(data.items()))
        after, _ = shuffle.guard(rev, brief, *director.rules(rev, brief))
        self.assertEqual(before["order"], ["z","m"])
        self.assertEqual(after["order"], ["a","m"])
        self.assertEqual(shuffle.change(data, before, after), "retake")

    def test_ignore_review_and_drop_order_only(self):
        import shuffle
        a = dict(order=[], drop=["p","q"], review=[["x","y"],["v"]])
        b = dict(order=[], drop=["q","p"], review=[["v"],["y","x"]])
        self.assertEqual(shuffle.change({}, a, b), "same")
        b["review"] = [["v","x"],["y"]]
        self.assertEqual(shuffle.change({}, a, b), "selection")

    def test_permutations_are_reproducible_and_unique(self):
        import shuffle
        for ids, count in ((tuple("x"), 0), (tuple("abcd"), 23), (tuple(range(10)), 173)):
            variants = list(shuffle.orders(ids))
            self.assertEqual(variants, list(shuffle.orders(ids)))
            self.assertEqual(len(set(variants)), count)
            self.assertNotIn(ids, variants)
            for row in variants:
                self.assertCountEqual(row, ids)

    def test_integration_and_full_corpus(self):
        import shuffle
        report = shuffle.experiment()
        for axis in ("assetId","arrival","segmentId"):
            self.assertGreater(report["controls"][axis]["trials"], 0)
            self.assertEqual(report["controls"][axis]["changes"], 0)
        for source, totals in report["totals"].items():
            cases = [c for c in report["cases"] if c["source"] == source]
            self.assertEqual(totals["originals"], len(cases))
            self.assertEqual(totals["variants"], sum(len(c["runs"])-1 for c in cases))
            for method in shuffle.METHODS:
                counts = totals[method]
                self.assertEqual(sum(counts.get(k, 0) for k in ("same","orderOnly","retake","selection")),
                                 totals["variants"])
        public = [c for c in report["cases"] if c["source"] == "public"]
        for case in public:
            self.assertEqual(case["runs"][0]["B1"], case["runs"][0]["guarded"])
        for case in report["cases"]:
            for row in case["runs"]:
                b1, guarded = row["B1"], row["guarded"]
                self.assertEqual([i for i in b1["order"] if i in guarded["order"]], guarded["order"])
                self.assertLessEqual(set(guarded["drop"]), set(b1["drop"]))
                for group in b1["review"]:
                    self.assertTrue(any(set(group) <= set(g) for g in guarded["review"]))
                for plan in (b1, guarded):
                    director.validate(plan, dict.fromkeys(row["input"]))
