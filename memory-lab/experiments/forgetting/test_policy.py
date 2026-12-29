"""Focused checks using only artificial data."""
import tempfile
import unittest
from pathlib import Path

from policy import Review, access, choose_cut, derive, plan_spans, survivors
from probe import invoke, save, stamp


class Selection(unittest.TestCase):
    def test_same_words_on_two_different_occasions(self):
        costs = {"试走通知": 1, "画会通知": 1}
        rules = {"画会入口": [{"画会通知"}], "试走入口": [{"试走通知"}]}
        self.assertEqual(choose_cut(costs, rules, forbid={"试走入口"},
                                   protect={"画会入口"}), {"试走通知"})

    def test_losing_one_source_and_revoking_the_fact_are_different(self):
        costs = {"a": 1, "b": 1}
        rules = {"place": [{"a"}, {"b"}]}
        self.assertEqual(choose_cut(costs, rules, remove={"a"}, protect={"place"}), {"a"})
        self.assertEqual(choose_cut(costs, rules, forbid={"place"}), {"a", "b"})

    def test_indirect_routes_share_a_premise(self):
        costs = {"comparison": 2, "amount": 3, "other": 3, "copy": 1}
        rules = {"computed": [{"comparison", "amount"}, {"comparison", "other"}],
                 "budget": [{"computed"}, {"copy"}]}
        self.assertEqual(choose_cut(costs, rules, forbid={"budget"}), {"comparison", "copy"})

    def test_an_unanchored_cycle_cannot_confirm_itself(self):
        rules = {"x": [{"y"}, {"base"}], "y": [{"x"}]}
        self.assertEqual(derive({"base"}, rules), {"x", "y", "base"})
        self.assertEqual(derive(set(), rules), set())

    def test_conflicts_missing_evidence_ties_and_size_limit_need_review(self):
        costs = {"a": 1, "b": 1}
        for protect, limit, proof in [({"a","b"}, 12, {"a","b"}), (set(),12,{"a","b"}),
                                      (set(),1,{"a","b"}), (set(),12,{"unknown"})]:
            with self.assertRaises(Review):
                choose_cut(costs, {"f": [proof]}, protect=protect, forbid={"f"}, limit=limit)

    def test_remainder_is_never_spliced_into_a_new_quote(self):
        raw = "🍎礼物；撤回这句；留封面。"
        intervals = survivors(raw, ["撤回这句；"])
        self.assertEqual([raw.encode()[a:b].decode() for a,b in intervals],
                         ["🍎礼物；","留封面。"])
        for cuts in [["重"], ["重复","复"], [""], ["无"]]:
            with self.assertRaises(Review):
                survivors("重复重", cuts)
        with self.assertRaises(Review):
            plan_spans(["一句"], {"action":"clarify","cuts":[]})


class Fading(unittest.TestCase):
    def pick(self, **options):
        state = dict(age=45, days=1, importance=.35, match=.8)
        state.update(options)
        return access(**state)

    def test_specific_recall_reaches_a_cold_record(self):
        self.assertEqual(self.pick(), "dormant")
        self.assertEqual(self.pick(intent="specific"), "recall")
        self.assertEqual(self.pick(days=4), "eligible")
        self.assertEqual(self.pick(pinned=True), "eligible")
        self.assertEqual(self.pick(match=.2, pinned=True), "no_match")

    def test_muting_and_expiry_are_not_erasure(self):
        self.assertEqual(self.pick(muted=True, pinned=True), "quiet")
        self.assertEqual(self.pick(muted=True, intent="specific"), "recall")
        self.assertEqual(self.pick(expired=True,intent="specific"), "inactive")
        self.assertEqual(self.pick(expired=True,intent="history"), "historical")

    def test_revocation_precedes_any_weight_or_scope(self):
        for mode in ["ambient","specific","history"]:
            self.assertEqual(self.pick(intent=mode,age=0,days=100,importance=1,
                                       match=1,pinned=True,revoked=True), "blocked")


class Store(unittest.TestCase):
    def test_support_null_alone_does_not_clean_a_summary_or_proof(self):
        # Same raw sources in both projections. In the second projection only
        # explicitly supported statements are rendered. No string masking.
        parent = Path(__file__).resolve().parents[3] / "data/acceptance"
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=parent) as folder:
            baseline = Path(folder)/"old.mem"
            clean = Path(folder)/"visible.mem"
            t = stamp(1)
            original = "生日礼物是相册，放在紫藤柜。"
            ribbon = "相册上贴蓝丝带。"
            cover = "封面用落日照片。"
            book = "周日去码头拿旧书。"
            invoke(baseline,"--source","demo","t1","user",t,"add","a","生日",
                   "紫藤柜里的礼物","礼物",original,raw=original,at=t)
            invoke(baseline,"--source","demo","t2","user",stamp(2),"--via","a",
                   "append","b","a","给紫藤柜的礼物贴蓝丝带。",raw=ribbon,at=stamp(2))
            invoke(baseline,"append","c","a",cover)
            invoke(baseline,"add","d",book)
            invoke(baseline,"link","edge","#3","#4","direct","顺路去紫藤柜找礼物")
            invoke(baseline,"forget","drop","a")
            self.assertIn('"support":[null]',invoke(baseline,"evidence","b"))
            self.assertIn("紫藤柜",invoke(baseline,"get","b"))
            self.assertIn("紫藤柜里的礼物",invoke(baseline,"show"))
            self.assertIn("顺路去紫藤柜",invoke(baseline,"export"))
            # The dependencies and retained source ranges below are given,
            # not inferred by this unit test.
            atoms = {"gift","place","ribbon","cover","book"}
            rules = {"title":[{"gift","place"}], "old_caption":[{"place","ribbon"}],
                     "reason":[{"place","book"}], "location":[{"place"}]}
            lost = choose_cut(dict.fromkeys(atoms,1),rules,forbid={"location"},
                              protect={"gift","ribbon","cover","book"})
            keep = derive(atoms-lost,rules)
            self.assertEqual(keep, {"gift","ribbon","cover","book"})
            # This is a fresh simulation of the allowed view. No mutation of an old ledger.
            if "ribbon" in keep:
                save(clean,"demo",2,ribbon)
            if "cover" in keep:
                invoke(clean,"add","c",cover)
            if "book" in keep:
                invoke(clean,"add","d",book)
            if "gift" in keep:
                save(clean,"demo",1,original,(0,len("生日礼物是相册".encode())))
            for query in [("show",),("export",),("get","v2"),("history","v2"),
                          ("list",),("deep","相册"),("search","生日礼物")]:
                self.assertNotIn("紫藤柜",invoke(clean,*query))
            view = invoke(clean,"list")
            for detail in ["蓝丝带","落日照片","旧书","生日礼物是相册"]:
                self.assertIn(detail,view)


if __name__=="__main__":
    unittest.main(verbosity=2)
