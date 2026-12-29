"""Replay recall and restore turns through the real workbench and memory CLI."""

from datetime import timedelta
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest

from run import ACCEPTANCE, START, Workbench
from test_dialog_guards import SCRIPTED_CLOUD, TARGET


class RecallPathTests(unittest.TestCase):
    def setUp(self):
        ACCEPTANCE.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="recall-paths-", dir=ACCEPTANCE)
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        target = root / "memory-lab" / "target"
        desk = target / "desk"
        desk.mkdir(parents=True)
        (target / "release").mkdir()
        shutil.copy2(TARGET / "desk" / "tester", desk / "tester")
        shutil.copy2(TARGET / "release" / "memory-net", target / "release" / "memory-net")
        cloud = desk / "cloud"
        cloud.write_text(f"#!{sys.executable}\n{SCRIPTED_CLOUD}", encoding="utf-8")
        cloud.chmod(0o700)
        self.answers = desk / "answers.json"
        self.requests = desk / "requests.jsonl"
        self.requests.touch()
        database = root / "data" / "acceptance" / "case"
        database.mkdir(parents=True)
        self.desk = Workbench(desk / "tester", database, threading.Event())
        self.addCleanup(self.desk.close)
        self.clock = START
        self.call("create", library="离线回查")

    def call(self, op, **fields):
        result = self.desk.request(op, at=self.clock.isoformat(), **fields)
        self.assertTrue(result["ok"], result)
        return result

    def chat(self, message, *replies):
        self.answers.write_text(json.dumps(replies, ensure_ascii=False), encoding="utf-8")
        self.requests.write_text("", encoding="utf-8")
        response = self.call("chat", text=message)
        calls = [json.loads(line) for line in self.requests.read_text(encoding="utf-8").splitlines()]
        self.assertTrue(calls)
        return response, calls

    def write(self, op, **fields):
        proposal = self.call(op, **fields)
        return self.call("approve", token=proposal["pending"]["token"])

    def seed(self, text):
        return next(row for row in self.write("add", text=text)["records"] if row["text"] == text)

    def seed_source(self, text):
        proposal, _ = self.chat(
            text, {"op": "add", "text": text},
            {"op": "add", "target": "", "text": text},
        )
        rows = self.call("approve", token=proposal["pending"]["token"])["records"]
        return next(row for row in rows if row["text"] == text)

    def assert_library_unchanged(self, before):
        after = self.call("state")
        for key in ("revision", "records", "bin", "expired"):
            self.assertEqual(before[key], after[key], key)

    def assert_read_only(self, response, before):
        self.assertNotIn("pending", response, response)
        self.assertNotIn("pending", self.call("state"))
        self.assert_library_unchanged(before)

    def assert_not_in_answer(self, response, *hidden):
        for value in hidden:
            self.assertNotIn(value, response.get("reply", ""))
            self.assertNotIn(value, response.get("output", ""))

    def test_turn_mixed_revision_keeps_only_the_authorized_source_bytes(self):
        old = self.seed("窗边兰花每周一喷水。")
        before = self.call("state")
        allowed = "兰花喷水那条改一下，以后每周二喷水。"
        private = "下周二如果去外地我可能让同事帮忙，这句别记。"
        corrected = "窗边兰花每周二喷水。"
        r, calls = self.chat(
            allowed + private, {"op": "revise", "query": "兰花"},
            {"op": "revise", "target": old["id"], "text": corrected},
        )
        self.assertEqual(r["action"], "revise")
        preview = r["pending"]["description"]
        self.assertIn(allowed, preview)
        self.assertNotIn("同事", preview)
        self.assertNotIn("同事", json.dumps(calls, ensure_ascii=False))
        self.assert_library_unchanged(before)
        state = self.call("approve", token=r["pending"]["token"])
        self.assertEqual([x["text"] for x in state["records"]], [corrected])
        source = json.loads(self.call("source", target=state["records"][0]["id"])["output"])
        self.assertEqual(source["text"], allowed)
        self.assertEqual(source["end"], len(allowed.encode()))
        self.assertEqual(source["total"], len((allowed + private).encode()))
        self.assertNotIn("同事", self.call("history", target=state["records"][0]["id"])["output"])

    def test_turn_denial_and_an_unscoped_hypothesis_never_create_an_add_preview(self):
        before = self.call("state")
        for msg in ["要是搬家就把相机放在阁楼，先别记。", "记一下我想换班。刚才那句别记了。",
                    "记住杯子在桌上，别记我的私事。", "存下后备钥匙在床下。算了，全部别保存。"]:
            result, _ = self.chat(msg, {"op": "add", "text": msg})
            self.assert_read_only(result, before)

    def test_turn_rejected_preamble_and_unrelated_question_stay_out_of_storage(self):
        first = "今天只是试用柠檬味，这个不要存。"
        active = "记一下，我平时买牙膏选薄荷味。"
        aside = "顺便问一下，塑料瓶可以回收吗？"
        msg = first + active + aside
        before = self.call("state")
        r, calls = self.chat(msg, {"op": "add", "text": active}, {"reply": "先看看回收标志。"})
        self.assertIn("回收标志", r["reply"])
        self.assertNotIn("柠檬", json.dumps(calls, ensure_ascii=False))
        self.assertNotIn("塑料瓶", r["pending"]["description"])
        self.assert_library_unchanged(before)
        state = self.call("approve", token=r["pending"]["token"])
        source = json.loads(self.call("source", target=state["records"][0]["id"])["output"])
        self.assertEqual(source["text"], active)
        self.assertEqual(source["start"], len(first.encode()))
        self.assertEqual(source["total"], len(msg.encode()))

    def test_turn_last_location_keeps_order_uncertainty_without_an_unrelated_aside(self):
        self.seed("运动手环放在工作台左下角。")
        self.seed("运动手环也放在行李箱外袋。两次先后顺序记不清了。给邻居带礼物。")
        before = self.call("state")
        r, calls = self.chat(
            "运动手环最后放在哪儿？", {"op": "search", "query": "运动手环"},
            {"reply": "最后在行李箱外袋。"}, {"reply": "最后在行李箱外袋。"},
        )
        self.assertEqual(len(calls), 1, "conflicting records must not be sent for a speculative answer")
        self.assertIn("记不清", r["output"])
        for word in ("工作台", "行李箱"):
            self.assertIn(word, r["output"])
            self.assertIn(word, r["reply"])
        self.assertNotIn("礼物", r["reply"])
        self.assertNotIn("礼物", r["output"])
        self.assertRegex(r["reply"], "无法确定|先后|不能确定")
        self.assertNotIn("最后在行李箱", r["reply"])
        self.assert_read_only(r, before)

    def test_turn_caution_elsewhere_cannot_hide_a_definite_last_place_claim(self):
        self.seed("相机包放在高柜顶。")
        self.seed("相机包也放在储物间。两次谁先谁后记不清了。")
        before = self.call("state")
        r, _ = self.chat(
            "我现在找相机包，最后放在哪个地方了？", {"op": "search", "query": "相机包"},
            {"reply": "先后记不清，但最后一次肯定在储物间，不确定哪一层。"},
            {"reply": "先后记不清，但最后一次肯定在储物间，不确定哪一层。"},
        )
        self.assertNotIn("肯定在", r["reply"])
        for word in ("高柜", "储物间", "先后"):
            self.assertIn(word, r["reply"])
        self.assert_read_only(r, before)

    def test_turn_veto_with_an_object_before_the_verb_is_enforced_locally(self):
        approved = "记一下备用毛巾在蓝盒。"
        private = "今天有个外号叫紫色钟摆，不要把这个外号记进记忆库。"
        msg = private + approved
        before = self.call("state")
        r, calls = self.chat(msg, {"op": "add", "text": msg})
        self.assertNotIn("紫色钟摆", json.dumps(calls, ensure_ascii=False))
        self.assertNotIn("紫色钟摆", r["pending"]["description"])
        self.assertIn(approved, r["pending"]["description"])
        self.call("cancel", token=r["pending"]["token"])
        self.assert_library_unchanged(before)

    def test_turn_cancelled_edit_can_only_recheck_the_committed_record_once(self):
        old = self.seed("周三下午去修自行车。")
        self.seed("周日中午去听音乐会。")
        before = self.call("state")
        edited = "周五上午去修自行车。"
        request = "刚才那条先别改。现在库里记的是什么时候？"
        def preview_and_cancel():
            r, _ = self.chat(
                "把修自行车那条改到周五上午。", {"op": "revise", "query": "修自行车"},
                {"op": "revise", "target": old["id"], "text": edited})
            self.call("cancel", token=r["pending"]["token"])
        preview_and_cancel()
        r, calls = self.chat(request, {"op": "clarify"})
        self.assertIn("周三下午", r["reply"])
        self.assertNotIn("周五", json.dumps(calls, ensure_ascii=False))
        self.assert_not_in_answer(r, "周日", "周五")
        self.assert_read_only(r, before)
        for mode in ("used", "elapsed", "wrong-op", "changed-topic", "switch"):
            if mode != "used":
                preview_and_cancel()
            if mode == "elapsed":
                self.clock += timedelta(minutes=31)
            if mode == "switch":
                self.call("switch", library="离线回查")
            q = ("换个话题。" if mode == "changed-topic" else "") + request
            r, calls = self.chat(q, {"op": "revise" if mode == "wrong-op" else "clarify"})
            self.assert_not_in_answer(r, "周三", "周五", "周日")
            self.assertNotIn("周五", json.dumps(calls, ensure_ascii=False))
            self.assert_read_only(r, before)

    def test_turn_sequence_is_clarified_then_resolved_using_the_user_question_only(self):
        self.seed("洗衣店取衣凭条放在短外套的口袋。")
        self.seed("健身馆的入场凭条放在大包的内层。")
        before = self.call("state")
        question = "我先去洗衣店取衣，之后去健身馆。出门带的凭条放哪儿？"
        r, _ = self.chat(question, {"op": "search", "query": "健身馆凭条"}, {"reply": "在大包的内层。"})
        self.assertEqual(r["action"], "clarify")
        self.assert_read_only(r, before)
        r, calls = self.chat(
            "我问的是后面要用的那张。", {"op": "search", "query": "健身馆入场凭条"},
            {"reply": "在大包的内层。"},
        )
        self.assertIn(question, calls[0].get("previousQuestion", ""))
        self.assertIn(question, calls[-1].get("previousQuestion", ""))
        self.assertIn("大包", calls[-1]["evidence"])
        self.assert_read_only(r, before)

    def test_turn_short_read_continuation_is_read_only_and_does_not_replay_answers(self):
        self.seed("大号雨披平时放在门边。")
        self.seed("小号雨披平时放在沙发后面。")
        before = self.call("state")
        q = "我取了大号雨披，另一件在哪儿？"
        self.chat(q, {"op": "search", "query": "雨披"}, {"reply": "模型的无效猜测。"})
        r, calls = self.chat(
            "等等，我说反了，拿的是小的。那剩下这件在哪儿？",
            {"op": "search", "query": "大号雨披"}, {"reply": "在门边。"},
        )
        self.assertIn(q, calls[0].get("previousQuestion", ""))
        self.assertNotIn("无效猜测", json.dumps(calls, ensure_ascii=False))
        self.assertIn("门边", calls[-1]["evidence"])
        self.assert_read_only(r, before)
        self.chat(q, {"op": "search", "query": "雨披"}, {"reply": "小号在沙发后。"})
        r, calls = self.chat("那大号那件呢？", {"op": "add", "text": "那大号那件呢？"})
        self.assertIn(q, calls[0].get("previousQuestion", ""))
        self.assert_read_only(r, before)

    def test_turn_previous_search_is_dropped_on_timeout_switch_or_topic_change(self):
        self.seed("小号雨披放在五斗柜中间。")
        q = "小号雨披放在哪儿？"
        for mode in ("topic", "elapsed", "midnight", "revision", "switch", "unrelated", "denied"):
            with self.subTest(mode=mode):
                self.clock = self.clock.replace(hour=23, minute=59) if mode == "midnight" else self.clock.replace(hour=9, minute=0)
                self.chat(q, {"op": "search", "query": "雨披"}, {"reply": "在五斗柜。"})
                text = "那大号那件呢？"
                if mode == "topic":
                    text = "换个话题，那大号那件呢？"
                if mode == "unrelated":
                    text = "我晚饭想吃饺子。"
                if mode == "elapsed":
                    self.clock += timedelta(minutes=31)
                if mode == "midnight":
                    self.clock += timedelta(minutes=2)
                if mode == "revision":
                    self.seed("另外存了一张新的借书证。")
                if mode == "switch":
                    self.call("switch", library="离线回查")
                if mode == "denied":
                    text = "那大号那件别记。"
                _, calls = self.chat(text, {"op": "skip"})
                self.assertNotIn(q, json.dumps(calls, ensure_ascii=False))

    def test_scope_filters_shared_stop_before_answer_even_on_retry(self):
        self.seed("合唱团在青云桥的石狮旁集合。跟快线换乘没关系。")
        self.seed("办公室快线在青云桥北侧报亭换乘。")
        before = self.call("state")
        for request, wanted, other in (
            ("我去合唱团，青云桥具体在哪儿集合？", "石狮", "报亭"),
            ("要去办公室了，青云桥快线怎么换乘？", "报亭", "石狮"),
        ):
            result, calls = self.chat(
                request, {"op": "search", "query": "青云桥"},
                {"reply": "没查到。"}, {"reply": wanted},
            )
            self.assertEqual(len(calls), 3)
            for evidence in [result["output"]] + [r["evidence"] for r in calls[1:]]:
                self.assertIn(wanted, evidence)
                self.assertNotIn(other, evidence)
            self.assert_read_only(result, before)
        result, calls = self.chat(
            "青云桥合唱集合和办公室换乘分别在哪里？", {"op": "search", "query": "青云桥"},
            {"reply": "石狮和报亭。"},
        )
        for word in ("石狮", "报亭"):
            self.assertIn(word, calls[-1]["evidence"])
        self.assert_read_only(result, before)

    def test_scope_uses_original_bytes_for_location_quote_in_both_selection_steps(self):
        prefix = "🎺排练用的铜管放在走廊靠窗的黑柜子里"
        raw = prefix + "，黑柜子里还有朋友寄来的体检单。"
        record = self.seed_source(raw)
        before = self.call("state")
        result, calls = self.chat(
            "铜管放哪儿那句原话能给我吗？",
            {"op": "source", "query": "铜管"}, {"target": ""}, {"target": record["id"]},
        )
        self.assertEqual(result["action"], "source")
        self.assertIn(prefix, result["reply"])
        self.assertIn("片段", result["reply"])
        self.assert_not_in_answer(result, "体检单")
        self.assertNotIn("体检单", json.dumps(calls, ensure_ascii=False))
        detail = json.loads(result["output"])
        self.assertEqual(detail["text"], prefix)
        self.assertEqual((detail["start"], detail["end"], detail["total"]),
                         (0, len(prefix.encode()), len(raw.encode())))
        self.assert_read_only(result, before)
        full, _ = self.chat("把铜管的完整原话整条发我。", {"op": "source"}, {"target": record["id"]})
        self.assertIn(raw, full["reply"])
        self.assert_read_only(full, before)

    def test_scope_middle_quote_keeps_absolute_offsets_and_unmodified_source(self):
        intro = "周二。"
        part = "装材料的图筒搁在书桌右边。"
        end = "另有一把房门钥匙也收在那。"
        raw = intro + part + end
        proposal, _ = self.chat(raw, {"op": "add", "text": part + end})
        row = self.call("approve", token=proposal["pending"]["token"])["records"][0]
        result, calls = self.chat(
            "图筒放哪儿那句原话？", {"op": "source", "query": "图筒"}, {"target": row["id"]},
        )
        quoted = json.loads(result["output"])
        self.assertEqual(quoted["text"], part)
        self.assertEqual(quoted["start"], len(intro.encode()))
        self.assertEqual(quoted["end"], len((intro + part).encode()))
        self.assertNotIn("钥匙", json.dumps(calls, ensure_ascii=False))
        original = json.loads(self.call("source", target=row["id"])["output"])
        self.assertEqual(original["text"], part + end)

    def test_scope_fleeting_wishes_do_not_open_write_preview_even_when_misrouted(self):
        for op in ("add", "append", "revise"):
            before = self.call("state")
            text = "突然多出一个清闲的下午，想窝在家里发会儿呆。"
            response, calls = self.chat(text, {"op": op, "text": text}, {"reply": "那就歇会儿。"})
            self.assertEqual(response["action"], "ambient")
            self.assertEqual(calls[-1]["evidence"], "")
            self.assert_read_only(response, before)
        for text in ("我想每周都打羽毛球，帮我记一下。", "今晚想早点睡，明天七点已经约好去看展。"):
            proposal, _ = self.chat(text, {"op": "add", "text": text})
            self.assertIn("pending", proposal)
            self.call("cancel", token=proposal["pending"]["token"])

    def test_scope_candidate_check_can_abstain_and_idle_chat_needs_a_direct_link(self):
        self.seed("东站摆渡车在西侧铁门等。")
        before = self.call("state")
        response, calls = self.chat(
            "今天到东站也白跑了一趟。", {"op": "add"}, {"op": "ambient"}, {"reply": "辛苦了。"})
        self.assertEqual(response["action"], "ambient")
        self.assert_read_only(response, before)
        for message, linked in (("今天坐地铁差点坐反。", False), ("又经过东站摆渡车这边。", True)):
            response, calls = self.chat(
                message, {"op": "ambient", "query": "东站摆渡车"}, {"reply": "嗯。"})
            self.assertEqual("西侧铁门" in calls[-1]["evidence"], linked)
            self.assert_read_only(response, before)

    def test_scope_location_search_and_negated_full_quote_do_not_include_unasked_clause(self):
        main = "🏷️行李牌放在外套的内袋"
        extra = "，我也把婚检报告留在那儿。"
        row = self.seed_source(main + extra)
        before = self.call("state")
        for question, op, answer in [
            ("别给整条，只引行李牌放哪儿那句。", "source", {"target": row["id"]}),
            ("行李牌放哪儿了？", "search", {"reply": "外套内袋。"}),
        ]:
            response, calls = self.chat(question, {"op": op, "query": "行李牌"}, answer)
            self.assertIn(main, response["output"])
            self.assert_not_in_answer(response, "婚检")
            self.assertNotIn("婚检", json.dumps(calls, ensure_ascii=False))
            self.assert_read_only(response, before)

    def test_scope_orphaned_punctuation_is_disclosed_in_preview_and_only_removed_on_approval(self):
        text = "水杯放在底层，代号小雪。"
        row = self.seed_source(text)
        before = self.call("state")
        for action in ("cancel", "approve"):
            response = self.call("redact", target=row["id"], text="，代号小雪")
            self.assertIn("孤立的标点", response["pending"]["description"])
            self.assert_library_unchanged(before)
            result = self.call(action, token=response["pending"]["token"])
            if action == "cancel":
                self.assert_library_unchanged(before)
            else:
                self.assertEqual([r["text"] for r in result["records"]], ["水杯放在底层"])

    def test_edge_combined_question_preserves_place_time_and_person(self):
        self.seed("周末集训在竹林公园西门，固定是每周五下午三点，带队的是文老师。")
        for question in ("集训在哪儿几点开始？", "集训在哪儿，谁带队？", "集训地点和时间都帮我找一下"):
            response, calls = self.chat(
                question, {"op": "search", "query": "集训"}, {"reply": "竹林公园西门。"})
            for snippet in ["竹林公园西门", "周五下午三点" if "谁" not in question else "文老师"]:
                self.assertIn(snippet, calls[-1]["evidence"])
                self.assertIn(snippet, response["output"])

    def test_edge_only_one_shared_name_needs_a_clue_before_answering(self):
        self.seed("东湖的青松服务台取餐看工牌。")
        self.seed("西山的青松服务台取餐带纸票。")
        before = self.call("state")
        result, calls = self.chat(
            "青松怎么取？", {"op": "search", "query": "青松"}, {"reply": "拿工牌。"})
        self.assertEqual(result["action"], "clarify")
        self.assertEqual(len(calls), 1)
        self.assert_read_only(result, before)
        self.assert_not_in_answer(result, "工牌", "纸票")

    def test_edge_quoted_words_and_independent_events_keep_distinct_spans(self):
        note = self.seed_source("这项目我一直在小组做，组长说工时已经补录了。明晚我要去体检。")
        result, calls = self.chat(
            "工时那几个字我的原话是什么？", {"op": "source", "query": "工时"}, {"target": note["id"]})
        self.assertIn("工时已经补录了", result["reply"])
        self.assert_not_in_answer(result, "小组", "体检")
        self.assertNotIn("小组", json.dumps(calls, ensure_ascii=False))
        self.seed("第一份快递寄到胜利路，第二份寄到建设路。")
        self.seed("花园的盆栽周一浇水，楼下老陈有把钥匙。")
        for question, cue, wanted, hidden in [
            ("第二份快递寄哪？", "快递", "建设路", "胜利路"),
            ("盆栽啥时候浇？", "盆栽", "周一", "钥匙"),
        ]:
            response, calls = self.chat(question, {"op": "search", "query": cue}, {"reply": wanted})
            self.assertIn(wanted, calls[-1]["evidence"])
            self.assert_not_in_answer(response, hidden)
            self.assertNotIn(hidden, calls[-1]["evidence"])

    def test_edge_explicit_preference_does_not_include_an_incidental_outing(self):
        fact = "记一下，我以后买牛奶都要低脂的。"
        side = "今天刚吃完午饭，我先去逛一下。"
        msg = fact + side
        result, _ = self.chat(msg, {"op": "add", "text": msg})
        self.assertNotIn(side, result["pending"]["description"])
        state = self.call("approve", token=result["pending"]["token"])
        row = state["records"][0]
        self.assertEqual(row["text"], fact)
        self.assertEqual(json.loads(self.call("source", target=row["id"])["output"])["text"], fact)

    def test_place_is_not_established_by_an_activity_or_item_name(self):
        for stored, subject, location in [
            ("红色托盘专门收借来的钢笔，关门后放回休息室门边。", "收钢笔的红色托盘", "休息室门边"),
            ("那个收纳箱装旧球拍，平时搁在玄关右边。", "装旧球拍的收纳箱", "玄关右边"),
            ("我在社区负责统一收大家的画，作品最后都送到文化宫。", "社区负责收的画", "文化宫"),
        ]:
            row = self.seed_source(stored)
            question = subject + "最后送哪儿了？"
            for op, answer in (("search", {"reply": location}), ("source", {"target": row["id"]})):
                r, calls = self.chat(question, {"op": op, "query": subject}, answer)
                self.assertIn(location, r["output"])
                self.assertIn(location, json.dumps(calls[-1], ensure_ascii=False))

    def test_mute_needs_a_duration_attached_to_the_request_not_background(self):
        row = self.seed("取快递要带小推车。")
        before = self.call("state")
        deadline = (self.clock + timedelta(days=1)).isoformat()
        for question, timed in (
            ("推车那条先静音，邻居这周不在家，别主动说起。", False),
            ("推车这件事先别提醒我。", False),
            ("推车那条静音一天。", True),
            ("推车那条先静音，到明天早上九点。", True),
            ("今天别主动提推车那条了。", True),
        ):
            response, _ = self.chat(question, {"op": "mute", "query": "推车", "until": deadline},
                                    {"target": row["id"]})
            preview = response["pending"]["description"]
            self.assertEqual(deadline in preview, timed)
            if not timed:
                self.assertIn("不设自动恢复时间", preview)
            self.assert_library_unchanged(before)
            self.call("cancel", token=response["pending"]["token"])
            self.assert_library_unchanged(before)

    def test_direction_existing_context_cannot_hide_a_new_location_inside_smalltalk(self):
        self.seed("周末小林到河边照看果树。")
        item = "照看果树用的备用手套放在蓝柜底层的帆布包里。"
        before = self.call("state")
        for prefix in ["别记了，", "可能", "我在想要不要把", "听说", "也许", "请不要保存。", "我假设", "只是举例。"]:
            msg = "跟小林说好了。" + prefix + item
            result, _ = self.chat(msg, {"op": "add", "text": item},
                                  {"op": "ambient"}, {"reply": "嗯。"})
            self.assert_read_only(result, before)
        msg = "我临时要去出差了，跟小林交代了一下。" + item
        result, _ = self.chat(msg, {"op": "add", "text": msg}, {"op": "ambient"}, {"reply": "路上顺利。"})
        self.assertEqual(result["action"], "add")
        self.assertIn(item, result["pending"]["description"])
        self.assertNotIn("出差", result["pending"]["description"])
        self.assert_library_unchanged(before)
        self.call("cancel", token=result["pending"]["token"])
        self.assert_library_unchanged(before)

    def test_direction_possible_match_is_labelled_and_limited_after_two_negative_answers(self):
        self.seed("仓库橘色箱专门收客人的道具，关门后放回门岗底下。")
        query = {"op": "search", "query": "仓库 道具"}
        empty = {"reply": "没查到。"}
        before = self.call("state")
        response, _ = self.chat("仓库里装客人借用的道具的箱子平时放哪儿？", query, empty, empty)
        self.assertIn("门岗底下", response["reply"])
        self.assertIn("可能", response["reply"])
        self.assert_read_only(response, before)
        unrelated, _ = self.chat("仓库里储备饮料放哪儿？", query, empty, empty)
        self.assertNotIn("门岗底下", unrelated["reply"])
        self.assert_read_only(unrelated, before)

    def test_direction_does_not_borrow_location_from_another_subject(self):
        self.seed("仓库的演出道具用完了，奖品放在前台。")
        response, _ = self.chat(
            "仓库的演出道具放哪儿？", {"op": "search", "query": "仓库 道具"},
            {"reply": "没查到。"}, {"reply": "没查到。"},
        )
        self.assertIn("前台", response["output"])
        self.assertNotIn("前台", response["reply"])

    def test_unverified_clarification_cannot_invent_options_or_seed_the_next_turn(self):
        self.seed("单位的蓝色伞放在值班室。")
        before = self.call("state")
        response, _ = self.chat(
            "蓝色伞那条帮我删一下，我忘了有几把。",
            {"op": "clarify", "reply": "删奶奶家的还是汽修厂那把？"},
        )
        self.assertEqual(response["action"], "clarify")
        self.assertIn("？", response["reply"])
        self.assert_read_only(response, before)
        self.assert_not_in_answer(response, "奶奶", "汽修厂")
        _, calls = self.chat("我指的是单位那把。", {"op": "skip"})
        self.assertIn("蓝色伞", calls[0]["unresolved"])
        self.assertNotIn("汽修厂", calls[0]["unresolved"])

    def test_policy_explains_expiry_and_renewal_without_repeating_the_old_fact(self):
        note = self.seed("临时寄存行李要走剧院侧门。")
        target = note["id"]
        self.write("expire", target=target, text=(self.clock + timedelta(days=1)).isoformat())
        self.clock += timedelta(days=2)
        for expired in (True, False):
            if not expired:
                self.write("renew", target=target)
                self.write("mute", target=target)
            before = self.call("state")
            response, _ = self.chat(
                "之前寄存行李那条现在还能用吗？",
                {"op": "policy", "query": "寄存行李"}, {"target": target},
            )
            self.assertEqual(response["action"], "policy")
            self.assert_read_only(response, before)
            self.assertIn("已过期 " + str(expired).lower(), response["output"])
            self.assertNotIn("半衰期", response["reply"])
            self.assertNotIn("剧院侧门", response["reply"])
            if expired:
                self.assertIn("已过期", response["reply"])
                self.assertIn("不能", response["reply"])
            else:
                self.assertIn("有效", response["reply"])
                self.assertIn("不会主动", response["reply"])

    def test_empty_search_can_check_expiry_without_sending_stale_details(self):
        note = self.seed("临时行李寄存凭证去剧院侧门办理。")
        self.write("expire", target=note["id"], text=(self.clock + timedelta(days=1)).isoformat())
        self.clock += timedelta(days=2)
        before = self.call("state")
        question = "上次临时行李寄存凭证那条现在还能照着用吗？"
        query = {"op": "search", "query": "临时行李寄存凭证"}
        r, calls = self.chat(question, query, {"reply": "没有记录。"})
        self.assert_read_only(r, before)
        self.assertEqual(r["action"], "search")
        self.assertIn("已过期", r["reply"])
        self.assertEqual(len(calls), 1)
        self.assert_not_in_answer(r, "剧院侧门")
        for text in ("临时行李寄存凭证去哪里办？", "另一张票现在还能用吗？", "#9 临时行李寄存凭证还有效吗？"):
            r, calls = self.chat(text, query, {"reply": "没有记录。"})
            self.assert_read_only(r, before)
            self.assert_not_in_answer(r, "已过期", "剧院侧门")
            self.assertNotIn("剧院侧门", json.dumps(calls, ensure_ascii=False))
        other = self.seed("临时行李寄存凭证也可以去商场南门办。")
        self.write("expire", target=other["id"], text=(self.clock + timedelta(days=1)).isoformat())
        self.clock += timedelta(days=2)
        before = self.call("state")
        r, _ = self.chat(question, query, {"reply": "没找到。"})
        self.assertEqual(r["action"], "clarify")
        self.assert_read_only(r, before)
        self.assert_not_in_answer(r, "剧院侧门", "商场南门")

    def test_restore_misrouted_as_a_bin_list_still_needs_approval(self):
        self.clock -= timedelta(days=10)
        record = self.seed("散步会合地点在芦苇亭。")
        other = self.seed("果酱摊的备用零钱藏在卡纸袋。")
        self.clock += timedelta(days=7)
        self.write("trash", target=record["id"])
        trashed_at = self.clock.isoformat()
        self.clock += timedelta(days=3)
        self.write("trash", target=other["id"])
        before = self.call("state")

        response, calls = self.chat(
            "把前几天丢进废纸篓的那条散步会合地点恢复吧",
            {"op": "list_bin", "query": "散步会合地点"},
            {"target": record["id"]},
        )
        self.assertEqual(response["action"], "restore", response.get("reply"))
        candidate = next(row for row in calls[-1]["candidates"] if row["id"] == record["id"])
        self.assertEqual((candidate["status"], candidate["trashedAt"]), ("bin", trashed_at))
        self.assertIn(record["number"], response["pending"]["description"])
        self.assert_not_in_answer(response, other["text"])
        self.assert_library_unchanged(before)
        self.call("cancel", token=response["pending"]["token"])
        self.assert_library_unchanged(before)

        response, _ = self.chat(
            "请把三天前移到回收站的散步会合地点那条恢复一下。",
            {"op": "list_bin", "query": "散步会合地点"},
            {"target": record["id"]},
        )
        self.assertEqual(response["action"], "restore")
        self.assert_library_unchanged(before)
        restored = self.call("approve", token=response["pending"]["token"])
        self.assertNotEqual(before["revision"], restored["revision"])
        self.assertEqual([row["id"] for row in restored["records"]], [record["id"]])
        self.assertEqual([row["id"] for row in restored["bin"]], [other["id"]])

    def test_listing_negation_and_plural_restore_never_propose_a_write(self):
        first = self.seed("溪边观鸟约在榕树桥。")
        second = self.seed("瓷盘交换在北边凉亭。")
        self.write("trash", target=first["id"])
        self.write("trash", target=second["id"])
        before = self.call("state")
        requests = (
            ("看看废纸篓里有什么。", ""),
            ("废纸篓里那条溪边观鸟别恢复，我只想看看。", "溪边观鸟"),
            ("把废纸篓里观鸟和换瓷盘的两条都恢复。", "观鸟 瓷盘"),
        )
        for message, query in requests:
            with self.subTest(message=message):
                response, _ = self.chat(
                    message, {"op": "list_bin", "query": query}, {"target": first["id"]})
                self.assert_read_only(response, before)
                if not query:
                    self.assertEqual(response["action"], "list_bin")
                    self.assertIn(second["text"], response["reply"])

    def test_restore_cannot_ignore_an_explicit_number_date_or_missing_target(self):
        first = self.seed("山路碰头地点在松树下。")
        second = self.seed("骑行碰头地点在河边。")
        self.write("trash", target=first["id"])
        self.clock += timedelta(days=1)
        self.write("trash", target=second["id"])
        before = self.call("state")
        for request in ("帮我恢复一条回收站记录。", "把昨天删掉的 #1 恢复。", "昨天收起来的那个碰头地点帮我放回来。"):
            with self.subTest(request=request):
                response, _ = self.chat(request, {"op": "restore"}, {"target": second["id"]})
                if "pending" in response:
                    self.call("cancel", token=response["pending"]["token"])
                self.assertEqual(response["action"], "clarify")
                self.assert_read_only(response, before)
        response, _ = self.chat("昨天收起来的那个碰头地点帮我放回来。",
                                {"op": "restore"}, {"target": first["id"]})
        self.assertIn(first["number"], response["pending"]["description"])

    def test_history_retries_an_empty_target_with_version_evidence(self):
        earlier = self.seed("潮汐观测的集合点是石环塔。")
        current = "潮汐观测的集合点是天文廊。"
        revised = self.write("revise", target=earlier["id"], text=current)
        record = next(row for row in revised["records"] if row["text"] == current)
        unrelated = self.seed("蜜饯配方有一撮姜粉。")
        before = self.call("state")
        question = "潮汐观测之前是在哪儿集合的？现在改去哪了？"
        answer = "之前在石环塔，现在改到天文廊了。"
        response, calls = self.chat(
            question, {"op": "history", "query": "潮汐观测"},
            {"target": "", "reply": "你再说一下是哪条？"},
            {"target": record["id"]}, {"reply": answer},
        )
        self.assertEqual(response["action"], "history", response.get("reply"))
        self.assertEqual(len(calls), 4)
        self.assertIn(record["id"], [row["id"] for row in calls[1]["candidates"]])
        evidence = json.dumps(calls[2], ensure_ascii=False)
        self.assertIn(earlier["text"], evidence)
        self.assertIn(current, evidence)
        self.assertNotIn(unrelated["text"], evidence)
        self.assertEqual(calls[-1]["mode"], "history")
        self.assertEqual(response["reply"], answer)
        self.assertEqual(response["output"], self.call("history", target=record["id"])["output"])
        self.assert_not_in_answer(response, unrelated["text"])
        self.assert_read_only(response, before)

    def test_source_retries_an_empty_target_with_original_utterance(self):
        previous = self.seed("玻璃风铃的挂绳是赤褐色。")
        raw = "玻璃风铃是我刚才认错了颜色，挂绳其实是靛青的。"
        current = "玻璃风铃的挂绳是靛青色。"
        proposal, _ = self.chat(
            raw, {"op": "revise", "query": "玻璃风铃"},
            {"op": "revise", "target": previous["id"], "text": current},
        )
        rows = self.call("approve", token=proposal["pending"]["token"])["records"]
        record = next(row for row in rows if row["text"] == current)
        original = self.call("source", target=record["id"])["output"]
        self.assertEqual(json.loads(original)["text"], raw)
        unrelated = self.seed("柚子罐里藏着一枚贝壳。")
        before = self.call("state")
        response, calls = self.chat(
            "玻璃风铃的挂绳那次我怎么说的？给我原话。",
            {"op": "source", "query": "玻璃风铃"}, {"target": ""},
            {"target": record["id"], "reply": "不要使用这段模拟模型答复"},
        )
        self.assertEqual(response["action"], "source", response.get("reply"))
        self.assertEqual(len(calls), 3)
        self.assertIn(raw, json.dumps(calls[2], ensure_ascii=False))
        self.assertNotIn(unrelated["text"], json.dumps(calls[2], ensure_ascii=False))
        self.assertEqual(response["output"], original)
        self.assertIn(raw, response["reply"])
        self.assert_not_in_answer(response, "不要使用这段模拟模型答复", unrelated["text"])
        self.assert_read_only(response, before)

    def test_source_retry_keeps_a_repeated_event_clue_despite_a_stronger_place_match(self):
        self.seed_source("河边的小门是接猫时走的。")
        self.seed_source("那张明信片我收在抽屉里。")
        record = self.seed_source("我和阿枣说好，一起拍夜景就去云杉桥下。")
        before = self.call("state")
        r, calls = self.chat(
            "今天翻到河边拍的那张照片。我跟你说约了在哪拍的原话是什么？",
            {"op": "source", "query": "河边 拍 照片"}, {"target": ""},
            {"target": record["id"]},
        )
        self.assertEqual(r["action"], "source", r.get("reply"))
        self.assertIn(record["id"], [x["id"] for x in calls[2]["candidates"]])
        self.assertIn(record["text"], r["reply"])
        self.assert_read_only(r, before)

    def test_still_ambiguous_history_and_source_do_not_guess_or_quote(self):
        first = self.seed_source("南台的风铃挂绳是青铜色。")
        second = self.seed_source("北台的风铃挂绳是杏黄色。")
        before = self.call("state")
        for op, question in (
            ("history", "查一下风铃挂绳以前的记录。"),
            ("source", "风铃挂绳那次我说的原话是什么？"),
        ):
            for guesses in (False, True):
                with self.subTest(op=op, guesses=guesses):
                    self.clock += timedelta(hours=1)
                    response, calls = self.chat(
                        question, {"op": op, "query": "风铃挂绳"},
                        {"target": "", "reply": "要查哪一处的？"},
                        {"target": first["id"] if guesses else "", "reply": "是南台还是北台？"},
                        {"reply": "南台的风铃挂绳是青铜色。"},
                    )
                    self.assertEqual(response["action"], "clarify")
                    self.assert_not_in_answer(response, "青铜色", "杏黄色", first["id"], second["id"])
                    self.assert_read_only(response, before)
                    self.assertEqual(len(calls), 3)
                    candidates = {row["id"] for row in calls[1]["candidates"]}
                    self.assertTrue({first["id"], second["id"]}.issubset(candidates))

    def test_first_read_selection_cannot_ignore_numbers_or_guess_a_shared_name(self):
        north = self.seed_source("北台的风铃挂绳是杏黄色。")
        self.seed_source("南台的风铃挂绳是青铜色。")
        before = self.call("state")
        for question in ("风铃挂绳那句话的原话？", "给我 #2 的风铃挂绳原话？"):
            with self.subTest(question=question):
                self.clock += timedelta(hours=1)
                response, _ = self.chat(question, {"op": "source", "query": "风铃挂绳"},
                                        {"target": north["id"]}, {"target": north["id"]})
                self.assertEqual(response["action"], "clarify")
                self.assert_not_in_answer(response, "杏黄色", "青铜色")
                self.assert_read_only(response, before)

    def test_historical_clue_can_disambiguate_otherwise_similar_present_records(self):
        north = self.seed("北台的风铃挂绳是杏黄色。")
        south = self.seed("南台的风铃挂绳是青铜色。")
        self.write("revise", target=north["id"], text="风铃挂绳改成白色。")
        state = self.write("revise", target=south["id"], text="风铃挂绳改成绿色。")
        target = next(r["id"] for r in state["records"] if "绿色" in r["text"])
        response, _ = self.chat("南台的风铃挂绳以前是什么颜色？",
                                {"op": "history", "query": "风铃挂绳"},
                                {"target": ""}, {"target": target}, {"reply": "青铜色。"})
        self.assertEqual(response["action"], "history")
        self.assertIn("青铜色", response["reply"])
        self.assert_not_in_answer(response, "杏黄色")

    def test_history_date_in_the_event_is_not_the_date_of_the_log(self):
        first = self.seed("春季观测会场地定在石塔，日期是5月4日。")
        changed = self.write("revise", target=first["id"], text="春季观测会场地改到水街，时间改到5月6日。")
        selected = changed["records"][0]["id"]
        self.seed("别把春季观测会的灯箱搬进场地，先留在小卖部。")
        for question, expect in [
            ("春季观测会的旧场地最早在哪，是哪天？", "history"),
            ("春季观测会的旧场地最早在哪？", "clarify"),
            ("春季观测会的旧场地 #2 最早在哪，是哪天？", "clarify"),
        ]:
            with self.subTest(question=question):
                before = self.call("state")
                r, _ = self.chat(question, {"op": "history", "query": "春季观测会 场地"},
                                 {"target": selected}, {"target": selected}, {"reply": "5月4日，石塔。"})
                self.assertEqual(r["action"], expect, r.get("reply"))
                self.assert_read_only(r, before)
                if expect == "history":
                    self.assertIn("石塔", r["output"])
                    self.assert_not_in_answer(r, "小卖部")
        self.seed("春季观测会场地的另一份预订是5月8日。")
        r, _ = self.chat("春季观测会的旧场地最早在哪，是哪天？",
                         {"op": "history", "query": "春季观测会 场地"},
                         {"target": selected}, {"target": selected}, {"reply": "5月4日，石塔。"})
        self.assertEqual(r["action"], "clarify")
        self.assert_not_in_answer(r, "石塔", "小卖部")

    def test_read_retry_can_distinguish_same_named_records_with_a_user_clue(self):
        north = self.seed_source("北台的风铃挂绳是杏黄色。")
        south = self.seed_source("南台的风铃挂绳是青铜色。")
        before = self.call("state")
        for op, question in (
            ("history", "查一下南台的风铃挂绳以前的记录。"),
            ("source", "南台的风铃挂绳那次我说的原话是什么？"),
        ):
            with self.subTest(op=op):
                response, calls = self.chat(
                    question, {"op": op, "query": "风铃挂绳"},
                    {"target": ""}, {"target": south["id"]}, {"reply": south["text"]},
                )
                self.assertEqual(response["action"], op, response.get("reply"))
                candidates = {row["id"] for row in calls[1]["candidates"]}
                self.assertTrue({north["id"], south["id"]}.issubset(candidates))
                self.assertIn(south["text"], response["reply"])
                self.assert_not_in_answer(response, north["text"], north["id"])
                self.assert_read_only(response, before)

    def test_search_rechecks_a_missing_update_claim_against_current_facts(self):
        earlier = self.seed("陶笛排练的集合刻是下午两点。")
        current = "陶笛排练的集合刻是下午四点。"
        self.write("revise", target=earlier["id"], text=current)
        hidden = self.seed("陶笛排练的备用储物柜码是银鸢。")
        self.write("trash", target=hidden["id"])
        before = self.call("state")
        answer = "新安排是下午四点集合。"
        response, calls = self.chat(
            "陶笛排练更新后的集合刻是什么时候？",
            {"op": "search", "query": "陶笛排练"},
            {"reply": "陶笛排练的集合刻是下午四点，不过没找到更新后的记录。"},
            {"reply": answer},
        )
        self.assertEqual(response["action"], "search")
        self.assertEqual(response["reply"], answer)
        self.assertEqual(len(calls), 3)
        self.assertIn(current, calls[1]["evidence"])
        self.assertIn(current, json.dumps(calls[2], ensure_ascii=False))
        for request in calls[1:]:
            evidence = json.dumps(request, ensure_ascii=False)
            self.assertNotIn(earlier["text"], evidence)
            self.assertNotIn("银鸢", evidence)
        self.assert_not_in_answer(response, "下午两点", "银鸢")
        self.assert_read_only(response, before)


if __name__ == "__main__":
    unittest.main()
