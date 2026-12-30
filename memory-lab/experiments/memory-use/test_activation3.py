"""Synthetic invariants and offline replay of the three already-labelled Phase 2 books."""
from datetime import datetime, timezone
import hashlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from activation3 import resolve
from association import _COHERENCE, _MARGIN, choose, eligible
from context import View
from frames import fingerprint


class Resolve(unittest.TestCase):
    def setUp(self):
        self.anchor = "我周末想把家里的旧打字机送去维修。"

    def test_continues_latest_topic(self):
        question = "那个还能用吗？"
        self.assertIn(self.anchor, resolve(question, [self.anchor, "好的。"]))

    def test_preserves_fresh_subject(self):
        question = "那个水泵该买多大？"
        self.assertEqual(resolve(question, [self.anchor]), question)

    def test_stops_at_topic_switch(self):
        question = "那个还能用吗？"
        self.assertEqual(resolve(question, [self.anchor, "换个话题"]), question)
        self.assertEqual(resolve(question, [self.anchor, "删除以前的全部内容"]), question)

    def test_uses_only_one_anchor(self):
        self.assertNotIn(self.anchor, resolve("那个还可以改吗？",
                                            [self.anchor, "我准备把工位上的演示方案改一下。"]))



class Gate(unittest.TestCase):
    def setUp(self):
        self.query = "雨刚停，等下准备在自行车店给自己的通勤车换车灯。"
        self.summary = "给通勤自行车换车灯时，我一般要有电量显示的防水款。"
        self.view = View([dict(version="v1", text=self.summary, explicit=True, ambient=True)])
        self.view.frames = dict(
            v1=dict(domains=["通勤", "购物"], event="给通勤自行车换车灯",
                    keys=["通勤自行车", "更换车灯", "防水车灯", "显示电量"])
        )
        self.view.intent = dict(route="personal", domains=["通勤", "购物"], event="给通勤车换车灯",
                                keys=["通勤自行车", "换自行车灯", "更换车灯", "自行车店"])

    def test_contextually_matched_entity_can_activate(self):
        chosen, trace = choose(self.query, self.view, set(), [])
        self.assertEqual(chosen, ["v1"])
        self.assertTrue(trace["levels"]["v1"]["support"])

    def test_same_words_with_another_purpose_abstain(self):
        self.view.intent = dict(route="personal", domains=["数码", "创作"], event="给模型制作车灯",
                                keys=["车灯", "模型制作", "仿真外观"])
        chosen, trace = choose("我在给火车模型画车灯，怎么加一圈亮边？", self.view, set(), [])
        self.assertFalse(chosen)
        self.assertFalse(trace["levels"]["v1"]["support"])

    def test_explicit_new_owner_with_shared_scene_abstains(self):
        self.view.intent["keys"].append("同事")
        chosen, trace = choose("我给同事买通勤自行车的车灯，帮我选一下。", self.view, set(), [])
        self.assertFalse(chosen)
        self.assertEqual(trace["levels"]["v1"]["conflict"], "different_beneficiary")

    def test_bias_and_resolved_query_preserve_policy(self):
        self.view.by["v1"]["ambient"] = False
        self.view.query = self.query
        self.view.bias = {"v1": 1}
        chosen, trace = choose("那个还来得及吗？", self.view, set(), [])
        self.assertFalse(chosen)
        self.assertNotIn("v1", trace["levels"])

    def test_side_error_abstains_even_with_resolved_query(self):
        self.view.side_error = "analysis_unavailable"
        self.view.query = self.query
        chosen, trace = choose("那个还来得及吗？", self.view, set(), [])
        self.assertFalse(chosen)
        self.assertTrue(trace["degraded"])
