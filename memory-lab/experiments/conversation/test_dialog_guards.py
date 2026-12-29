"""Exercise conversational safeguards in the real Manager with scripted model replies."""

from datetime import datetime, timedelta
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest

from run import ACCEPTANCE, Workbench


TARGET = Path(__file__).resolve().parents[2] / "target"
START = datetime.fromisoformat("2026-12-31T23:59:00+08:00")

# Only parsed model inputs are recorded. The test process never configures a key.
SCRIPTED_CLOUD = '''
import json
from pathlib import Path
import sys

if sys.argv[1:] == ["--available"]:
    print("available")
elif sys.argv[1:] == ["--session"]:
    folder = Path(__file__).parent
    answers = folder / "answers.json"
    for line in sys.stdin:
        request = json.loads(line)
        assert request["provider"] == "openai" and not request["key"]
        payload = json.loads(request["input"].partition("\\n")[2])
        with (folder / "requests.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(payload, ensure_ascii=False) + "\\n")
        replies = json.loads(answers.read_text(encoding="utf-8"))
        if not replies:
            print(json.dumps({"error": "No scripted reply"}), flush=True)
            continue
        answer, *remaining = replies
        answers.write_text(json.dumps(remaining, ensure_ascii=False), encoding="utf-8")
        print(json.dumps({"answer": answer, "model": "offline-fixture"}), flush=True)
else:
    raise SystemExit(2)
'''


class DialogGuardTests(unittest.TestCase):
    def setUp(self):
        ACCEPTANCE.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="dialog-guards-", dir=ACCEPTANCE)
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
        self.call("create", library="隔离对话")

    def call(self, op, **fields):
        result = self.desk.request(op, at=self.clock.isoformat(), **fields)
        self.assertTrue(result["ok"], result)
        return result

    def chat(self, message, *answers):
        self.answers.write_text(json.dumps(answers, ensure_ascii=False), encoding="utf-8")
        result = self.desk.request("chat", at=self.clock.isoformat(), text=message)
        requests = [json.loads(line) for line in self.requests.read_text(encoding="utf-8").splitlines()]
        self.requests.write_text("", encoding="utf-8")
        self.assertTrue(requests, result)
        return result, requests

    def approve(self, response, action, before):
        self.assertTrue(response["ok"], response)
        self.assertEqual(response["revision"], before["revision"])
        self.assertEqual(response["action"], action)
        result = self.call("approve", token=response["pending"]["token"])
        self.assertNotEqual(result["revision"], before["revision"])
        return result

    def seed(self, text):
        before = self.call("state")
        result = self.approve(self.call("add", text=text), "add", before)
        return next(row for row in result["records"] if row["text"] == text)

    def assert_no_write(self, response, before):
        self.assertNotIn("pending", response, response)
        after = self.call("state")
        self.assertNotIn("pending", after, after)
        for key in ("revision", "records", "bin", "expired"):
            self.assertEqual(after[key], before[key])

    def clarify_plant(self):
        result, _ = self.chat("把那盆植物的记录先收起来。", {
            "op": "clarify", "reply": "你指的是南窗还是阳台那盆？",
        })
        self.assertEqual(result["action"], "clarify")

    def test_empty_library_add_preserves_original_and_waits_for_approval(self):
        before = self.call("state")
        text = "玻璃珠放在藤盒里。"
        response, requests = self.chat(text, {"op": "add", "query": "玻璃珠", "text": text})
        self.assertEqual(len(requests), 1, requests)
        result = self.approve(response, "add", before)
        self.assertEqual([row["text"] for row in result["records"]], [text])

    def test_candidate_check_can_distinguish_replacement_append_and_new_fact(self):
        old = self.seed("玻璃珠放在木盒里。")
        examples = [
            ("刚才说反了，玻璃珠放在藤盒里。", "add", "revise", "玻璃珠放在藤盒里。"),
            ("补充一下，玻璃珠是外婆送的。", "revise", "append", "玻璃珠是外婆送的。"),
            ("今天还买了一颗蓝色玻璃珠。", "append", "add", "今天还买了一颗蓝色玻璃珠。"),
        ]
        expected = set()
        target = old
        for message, routed, action, body in examples:
            before = self.call("state")
            response, requests = self.chat(
                message, {"op": routed, "query": "玻璃珠", "text": body},
                {"op": action, "target": "" if action == "add" else target["id"], "text": body},
            )
            self.assertGreaterEqual(len(requests), 2, (action, requests))
            candidates = requests[-1]["candidates"]
            self.assertIn(target["id"], [row["id"] for row in candidates])
            updated = self.approve(response, action, before)["records"]
            expected.add(body)
            self.assertEqual({row["text"] for row in updated}, expected)
            row = next(row for row in updated if row["text"] == body)
            if action == "revise":
                self.assertEqual(row["number"], old["number"])
                self.assertNotEqual(row["id"], old["id"])
                target = row
            else:
                self.assertNotEqual(row["number"], old["number"])

    def test_candidate_check_rejects_invalid_operation_target_and_invented_new_text(self):
        row = self.seed("玻璃珠放在木盒里。")
        before = self.call("state")
        message = "更正一下，玻璃珠放在藤盒里。"
        body = "玻璃珠放在藤盒里。"
        for decision in (
            {"op": "trash", "target": row["id"], "text": body},
            {"op": "revise", "target": "不存在的版本", "text": body},
            {"op": "add", "target": row["id"], "text": body},
            {"op": "add", "target": "", "text": "玻璃珠放在铁盒里。"},
        ):
            with self.subTest(decision=decision):
                response, requests = self.chat(
                    message, {"op": "revise", "query": "玻璃珠", "text": body}, decision,
                )
                try:
                    self.assertIn("candidates", requests[-1], requests)
                    self.assert_no_write(response, before)
                finally:
                    if "pending" in response:
                        self.call("cancel", token=response["pending"]["token"])

    def test_same_name_trash_cannot_use_a_guessed_candidate(self):
        south = self.seed("南窗的薄荷每周浇水两次。")
        self.seed("阳台的薄荷每周浇水一次。")
        before = self.call("state")
        response, _ = self.chat(
            "把薄荷那条记录先收起来。", {"op": "trash", "query": "薄荷"},
            {"target": south["id"], "text": "", "whole": False, "reply": ""},
        )
        self.assert_no_write(response, before)

    def test_reminder_mixed_with_archiving_never_offers_a_write(self):
        row = self.seed("薄荷目前放在南窗。")
        before = self.call("state")
        response, _ = self.chat(
            "明天提醒我给薄荷换盆，顺便把薄荷的记录先收起来。",
            {"op": "trash", "query": "薄荷"},
            {"target": row["id"], "text": "", "whole": False, "reply": ""},
        )
        self.assert_no_write(response, before)

    def test_previous_days_unresolved_question_is_not_sent_to_model(self):
        self.clarify_plant()
        self.clock += timedelta(minutes=2)
        _, requests = self.chat("南窗那盆。", {"op": "skip"})
        self.assertFalse(requests[0].get("unresolved"), requests[0])

    def test_same_day_brief_answer_can_continue_the_unresolved_question(self):
        self.clarify_plant()
        _, requests = self.chat("南窗那盆。", {"op": "skip"})
        self.assertTrue(requests[0].get("unresolved"), requests[0])

    def test_same_day_new_topic_is_not_given_the_unresolved_question(self):
        self.clarify_plant()
        _, requests = self.chat("换个话题，今天的风真舒服。", {"op": "skip"})
        self.assertFalse(requests[0].get("unresolved"), requests[0])

    def test_archive_needs_an_explicit_removal_even_with_only_one_record(self):
        plant = self.seed("温室的番茄在左排。")
        before = self.call("state")
        for phrase in ("番茄那条先别提醒了。", "不要删掉番茄的记录。", "番茄那条还在吗？"):
            with self.subTest(phrase=phrase):
                r, _ = self.chat(phrase, {"op": "trash", "query": "番茄"}, {"target": plant["id"]})
                if "pending" in r:
                    self.call("cancel", token=r["pending"]["token"])
                self.assert_no_write(r, before)

    def test_partial_intent_cannot_be_expanded_even_when_both_model_steps_say_whole(self):
        plant = self.seed("温室的番茄在左排，品种是红星。")
        before = self.call("state")
        r, _ = self.chat("只撤回番茄的品种这一小段，别的保留。", {"op": "redact", "query": "番茄"},
                         {"target": plant["id"], "text": "", "whole": True})
        self.assert_no_write(r, before)

    def test_same_name_alternative_beyond_eight_needs_a_real_discriminator(self):
        plant = self.seed("南窗薄荷每三天浇水。")
        for i in range(9):
            self.seed(f"花台{i}号薄荷每三天浇水。")
        before = self.call("state")
        r, _ = self.chat("把薄荷那条归档。", {"op": "trash", "query": "薄荷"}, {"target": plant["id"]})
        self.assert_no_write(r, before)
        r, _ = self.chat("南窗那盆。", {"op": "trash", "query": "南窗薄荷"}, {"target": plant["id"]})
        after = self.approve(r, "trash", before)
        self.assertEqual([x["id"] for x in after["bin"]], [plant["id"]])

    def test_explicit_correction_without_a_match_is_not_a_new_record(self):
        before = self.call("state")
        message = "更正之前那条记录，时间改成下午两点。"
        r, _ = self.chat(message, {"op": "add", "query": "时间", "text": message})
        self.assert_no_write(r, before)

    def test_stale_or_cancelled_context_is_not_reused(self):
        self.clock = self.clock.replace(hour=9)
        self.clarify_plant()
        self.clock += timedelta(minutes=31)
        _, calls = self.chat("南窗那盆。", {"op": "skip"})
        self.assertFalse(calls[0]["unresolved"])
        self.clarify_plant()
        p = self.call("add", text="要取消的提案")
        self.call("cancel", token=p["pending"]["token"])
        _, calls = self.chat("南窗那盆。", {"op": "skip"})
        self.assertFalse(calls[0]["unresolved"])

    def test_archive_status_question_and_wrong_object_are_not_removal_requests(self):
        plant = self.seed("阳台薄荷每周浇水一次。")
        before = self.call("state")
        for phrase, cue in (("我上次把薄荷归档了吗？", "薄荷"), ("删掉北窗薄荷那条。", "北窗薄荷")):
            with self.subTest(phrase=phrase):
                r, _ = self.chat(phrase, {"op": "trash", "query": cue}, {"target": plant["id"]})
                if "pending" in r:
                    self.call("cancel", token=r["pending"]["token"])
                self.assert_no_write(r, before)

    def test_redaction_respects_explicit_fragment_and_never_infers_whole_from_this(self):
        plant = self.seed("温室的番茄在左排，品种是红星。")
        before = self.call("state")
        for phrase, note, part in (
            ("把这条番茄记录的品种撤回。", "", ""),
            ("只撤回“品种是红星”。", "品种是红星", "温室的番茄在左排"),
        ):
            with self.subTest(phrase=phrase):
                r, _ = self.chat(phrase, {"op": "redact", "query": "番茄", "text": note},
                                 {"target": plant["id"], "text": part, "whole": not part})
                if "pending" in r:
                    self.call("cancel", token=r["pending"]["token"])
                self.assert_no_write(r, before)

    def test_ambiguous_append_does_not_bind_to_a_same_named_sibling(self):
        a = self.seed("南窗的薄荷每周浇水两次。")
        self.seed("阳台的薄荷每周浇水一次。")
        before = self.call("state")
        note = "薄荷是外婆送的。"
        r, _ = self.chat("补充一下，" + note, {"op": "append", "query": "薄荷"},
                         {"op": "append", "target": a["id"], "text": note})
        self.assert_no_write(r, before)

    def test_multiple_answers_keep_the_same_original_deadline_and_request(self):
        self.clock = self.clock.replace(hour=10)
        before = self.call("state")
        self.chat("更正之前那条记录，改成每周两次。", {"op": "clarify", "reply": "是南窗还是阳台？"})
        self.clock += timedelta(minutes=15)
        self.chat("南窗那盆。", {"op": "clarify", "reply": "大盆还是小盆？"})
        self.clock += timedelta(minutes=10)
        r, calls = self.chat("大盆那条。", {"op": "add", "text": "大盆那条。"})
        self.assertIn("南窗那盆", str(calls[0]["unresolved"]))
        self.assert_no_write(r, before)
        self.clock += timedelta(minutes=6)
        _, calls = self.chat("南窗那盆。", {"op": "skip"})
        self.assertFalse(calls[0]["unresolved"])

    def test_time_adverb_is_not_part_of_the_named_object(self):
        row = self.seed("春游要在车站东侧集合。")
        self.seed("秋游要在车站西侧集合。")
        before = self.call("state")
        for phrase in ("把早先春游那条先归档。", "将当初春游那条先收起来吧。"):
            with self.subTest(phrase=phrase):
                result, _ = self.chat(phrase, {"op": "trash", "query": "春游"},
                                      {"target": row["id"]})
                self.assertEqual(result["action"], "trash")
                self.assertIn(row["number"], result["pending"]["description"])
                self.call("cancel", token=result["pending"]["token"])
                self.assertEqual(self.call("state")["revision"], before["revision"])

    def test_positional_fragment_is_bound_to_one_complete_clause(self):
        row = self.seed("小屋门外有棵樱桃树，备用钥匙交给了邻居。")
        before = self.call("state")
        for chosen in ("小屋门外有棵樱桃树", "邻居", "，备用钥匙交给了邻居"):
            with self.subTest(chosen=chosen):
                result, _ = self.chat(
                    "樱桃树那条只忘掉后半句关于钥匙的内容，前半句保留。",
                    {"op": "redact", "query": "樱桃树", "text": "后半句关于钥匙的内容"},
                    {"target": row["id"], "text": chosen, "whole": False})
                if not chosen.startswith("，"):
                    self.assert_no_write(result, before)
                    continue
                self.assertIn("仅撤回「" + chosen + "」", result.get("pending", {}).get("description", ""))
                after = self.approve(result, "redact", before)
                retained = "".join(x["text"] for x in after["records"])
                self.assertIn("樱桃树", retained)
                self.assertNotIn("钥匙", retained)
                self.assertNotIn("邻居", retained)


if __name__ == "__main__":
    unittest.main()
