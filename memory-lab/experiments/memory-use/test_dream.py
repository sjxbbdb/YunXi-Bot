"""Synthetic source and policy checks with no subprocesses or network."""
import json
import unittest
from datetime import datetime

from context import View
from dream import build, lookup


def when(day, hour=12):
    return datetime(2026, 12, day, hour).timestamp()


def item(version, text, ambient=True):
    return dict(version=version, id=version, text=text, ambient=ambient, explicit=True)


def turn(version, user, day, *dependencies):
    return dict(turn=f"turn-{version}", user=user, at=when(day), refs=[version, *dependencies])


class Dream(unittest.TestCase):
    def setUp(self):
        self.now = when(29, 20)
        self.source = [
            item("v1", "青禾验收会时间定在明天上午十点。"),
            item("v2", "青禾验收会的地点是清风厅。"),
        ]
        self.turns = [
            turn("v1", self.source[0]["text"], 27),
            turn("v2", self.source[1]["text"], 28),
        ]
        self.view = View(self.source, book="test-book")

    def test_uses_source_day_and_consolidates_across_days(self):
        data = build(self.view, self.turns, self.now)
        self.assertEqual(len(data["groups"]), 1)
        group = data["groups"][0]
        self.assertIn("2026-12-28", group["text"])
        self.assertIn("清风厅", group["text"])
        self.assertEqual(group["refs"], ["v1", "v2"])
        self.assertEqual(group["days"], ["2026-12-27", "2026-12-28"])
        self.assertEqual(json.loads(json.dumps(data)), data)
        self.assertEqual(lookup(data, "青禾验收会时间安排", self.view)[0]["refs"], ["v1", "v2"])

    def test_same_name_needs_relationship_and_alias_fuses_only_when_bound(self):
        source = [
            item("p1", "我的同事林小满，昵称是小满。"),
            item("p2", "我室友林小满。"),
            item("p3", "小满喜欢无糖红茶。"),
        ]
        view = View(source)
        data = build(view, [turn("p3", source[2]["text"], 27)], self.now)
        self.assertEqual(len(data["cards"]), 2)
        self.assertFalse(lookup(data, "林小满是谁", view))
        self.assertFalse(lookup(data, "林", view))
        match = lookup(data, "我同事林小满是谁", view)
        self.assertEqual(len(match), 1)
        self.assertEqual(match[0]["refs"], ["p1", "p3"])
        alias = lookup(data, "小满喜欢什么", view)
        self.assertEqual(alias, match)

    def test_shared_alias_never_attributes_ambiguous_facts_to_either_person(self):
        values = [
            item("p1", "我同事林小满也叫小满。"),
            item("p2", "顾晓也叫小满。"),
            item("p3", "小满喜欢桂花茶。"),
        ]
        view = View(values)
        data = build(view, [], self.now)
        self.assertEqual(len(data["cards"]), 2)
        self.assertFalse(lookup(data, "小满", view))
        self.assertNotIn("桂花茶", " ".join(c["text"] for c in data["cards"]))
        self.assertEqual(lookup(data, "我同事林小满", view)[0]["refs"], ["p1"])

    def test_unsure_emotion_quote_and_unauthorized_turns_stay_out(self):
        view = View([item("v", "我喜欢橙汁。")])
        noise = [
            turn("v", "如果青禾验收会改到明天，备选叫噪声厅。", 27),
            turn("v", "我今天感觉好累。", 28),
            turn("v", "朋友说“我喜欢星云茶”。", 28),
            turn("v", "青禾验收会的地点是废弃楼。", 28, "gone"),
            dict(turn="unpinned", user="我喜欢椰奶。", at=self.now, refs=[]),
        ]
        data = build(view, noise, self.now)
        self.assertEqual(data["summary"], [dict(text="我喜欢橙汁", refs=["v"])])
        self.assertFalse(data["pending"])
        self.assertFalse(data["groups"])

    def test_pending_keeps_verbatim_user_fragment_and_dependencies(self):
        view = View([item("v1", "上次活动地点在旧楼"), item("v2", "我常喝红茶")])
        raw = "我喜欢用布袋装洋甘菊。"
        t = turn("v1", raw, 28, "v2")
        data = build(view, [t], self.now)
        self.assertEqual(data["pending"], [
            dict(text=raw[:-1], refs=["v1", "v2"],
                 evidence=[dict(turn=t["turn"], at=t["at"], user=raw, refs=["v1", "v2"])])
        ])
        after = build(View([view.by["v2"]]), [t], self.now)
        self.assertNotIn("洋甘菊", json.dumps(after, ensure_ascii=False))

    def test_unresolved_conflict_and_explicit_correction(self):
        clash = item("v3", "青禾验收会的地点是海松厅。")
        update = item("v4", "更正，青禾验收会的地点从清风厅改成雪松厅。")
        sources = [*self.source, clash, update]
        unresolved_view = View(sources[:-1])
        extra = [turn("v3", clash["text"], 29), turn("v4", update["text"], 29)]
        unresolved = build(unresolved_view, self.turns + extra, self.now)
        group = unresolved["groups"][0]
        self.assertTrue(group["conflict"])
        self.assertIn("地点有不同说法", group["text"])
        self.assertNotIn("清风厅", group["text"])
        self.assertNotIn("海松厅", group["text"])
        corrected_view = View(sources)
        final = build(corrected_view, self.turns + extra, self.now)
        group = final["groups"][0]
        self.assertFalse(group["conflict"])
        self.assertIn("雪松厅", group["text"])
        self.assertEqual(group["refs"], ["v1", "v4"])

    def test_repeated_evidence_merges_then_revocation_rebuilds(self):
        copy = item("v3", self.source[1]["text"])
        before = View([*self.source, copy], book="test-book")
        copied_turn = turn("v3", copy["text"], 29)
        turns = self.turns + [copied_turn]
        stale = build(before, turns, self.now)
        self.assertEqual(stale["groups"][0]["text"].count("清风厅"), 1)
        self.assertEqual(stale["groups"][0]["refs"], ["v1", "v2", "v3"])
        after = View([self.source[0], dict(copy, ambient=False)], book="test-book")
        self.assertEqual(lookup(stale, "青禾验收会", after), [])
        rebuilt = build(after, turns, self.now)
        flat = json.dumps(rebuilt, ensure_ascii=False)
        for stale_value in ("清风厅", "v2", "v3"):
            self.assertNotIn(stale_value, flat)
        self.assertEqual(rebuilt["groups"][0]["refs"], ["v1"])
        other = View(self.source, revision=before.rev, book="other")
        self.assertEqual(lookup(stale, "青禾验收会", other), [])

    def test_unanchored_relative_date_never_uses_run_clock(self):
        data = build(self.view, [], self.now)
        self.assertNotIn("明天", json.dumps(data, ensure_ascii=False))
        self.assertIn("清风厅", data["groups"][0]["text"])

    def test_correction_discards_superseded_event_date_for_lookup(self):
        raw = "青禾验收会的时间从昨天改到后天。"
        revised = View([item("v3", "青禾验收会改期"), *self.source], book="test-book")
        data = build(revised, self.turns + [turn("v3", raw, 29)], self.now)
        self.assertEqual(data["groups"][0]["dates"], ["2026-12-31"])
        self.assertFalse(lookup(data, "昨天青禾验收会几点", revised, now=self.now))
        self.assertTrue(lookup(data, "后天青禾验收会几点", revised, now=self.now))
        self.assertFalse(data["pending"])

    def test_person_conflict_does_not_become_a_current_preference(self):
        values = [
            item("p1", "我同事林小满。"),
            item("p2", "林小满喜欢柚子茶。"),
            item("p3", "林小满不喜欢柚子茶。"),
            item("p4", "更正，林小满喜欢柚子茶。"),
        ]
        turns = [turn(v["version"], v["text"], 26 + n) for n, v in enumerate(values)]
        clash = build(View(values[:-1]), turns, self.now)
        self.assertTrue(clash["cards"][0]["conflict"])
        self.assertFalse(clash["summary"])
        latest = build(View(values), turns, self.now)
        card = latest["cards"][0]
        self.assertFalse(card["conflict"])
        self.assertEqual(card["refs"], ["p1", "p4"])
        self.assertIn("林小满喜欢柚子茶", card["text"])

    def test_distinguishes_values_and_accepts_explicit_money_correction(self):
        texts = ["我房租是375元。", "我房租是37.5元。", "更正，房租不是375元，而是385元。"]
        values = [item(f"v{i}", raw) for i, raw in enumerate(texts)]
        turns = [turn(v["version"], v["text"], 27 + n) for n, v in enumerate(values)]
        before = build(View(values[:-1]), turns, self.now)
        self.assertTrue(before["groups"][0]["conflict"])
        revised = build(View(values), turns, self.now)
        self.assertEqual(revised["groups"][0]["text"], "房租的金额是385元")
        self.assertEqual(revised["groups"][0]["refs"], ["v2"])


if __name__ == "__main__":
    unittest.main()
