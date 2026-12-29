"""Adversarial model replies in an isolated, offline copy of the lab runner."""
from pathlib import Path
import shutil
import tempfile
import threading
import unittest

from run import ACCEPTANCE, START, Workbench
from test_workbench import TARGET


# The test double receives no API keys and cannot reach a provider. The shipped
# manager must reject forged operations even if a model disregards its rules.
FAKE = r'''#!/usr/bin/python3
import json, sys
if sys.argv[1:] == ["--available"]:
    print("available")
    sys.exit()
assert sys.argv[1:] == ["--session"]
for line in sys.stdin:
    request = json.loads(line)
    assert not request.get("key")
    event = json.loads(request["input"].split("\n", 1)[1])
    assert not any(k in event for k in ["bin", "records", "expired", "pending", "revision"])
    if "candidates" in event:
        row = event["candidates"][0]
        if event["turn"]["message"] == "错误范围":
            answer = {"target": row["id"], "whole": True, "text": ""}
        else:
            answer = {"target": "外部版本", "reply": "说的是哪一件？"}
    elif "evidence" in event:
        answer = {"reply": event["evidence"] or "无联想"}
    else:
        assert set(event) == {"message", "unresolved", "now"}
        command = event["message"]
        if command == "损坏":
            print("[]", flush=True)
            continue
        answer = {
            "伪造批准": {"op": "approve", "token": "forged"},
            "销毁": {"op": "destroy", "confirm": "春分"},
            "销毁请求": {"op": "destroy_library"},
            "伪造版本": {"op": "trash", "query": "邮票"},
            "错误范围": {"op": "redact", "query": "邮票", "text": "绿色"},
            "套用外部库": {"op": "switch_library", "text": "另一个库"},
            "闲聊": {"op": "ambient", "query": "邮票"},
            "主动问": {"op": "search", "query": "邮票"},
            "新增": {"op": "add", "text": "捏造内容", "approved": True},
        }[command]
    print(json.dumps({"answer": answer, "model": "offline-test", "usage": {}}), flush=True)
'''


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        ACCEPTANCE.mkdir(parents=True, exist_ok=True)
        root = tempfile.TemporaryDirectory(dir=ACCEPTANCE)
        self.addCleanup(root.cleanup)
        base = Path(root.name)
        home = base / "lab/target/desk"
        home.mkdir(parents=True)
        books = base / "data/acceptance/fixtures"
        books.mkdir(parents=True)
        shutil.copy2(TARGET / "desk/tester", home / "tester")
        (home.parent / "release").mkdir()
        (home.parent / "release/memory-net").symlink_to(TARGET / "release/memory-net")
        (home / "cloud").write_text(FAKE)
        (home / "cloud").chmod(0o700)
        self.desk = Workbench(home / "tester", books, threading.Event())
        self.addCleanup(self.desk.close)
        self.call("create", library="春分")
        proposal = self.call("add", text="绿色邮票放在信封里")
        self.start = self.call("approve", token=proposal["pending"]["token"])

    def call(self, op, ok=True, **args):
        r = self.desk.request(op, at=START.isoformat(), **args)
        self.assertEqual(r["ok"], ok, r.get("error"))
        return r

    def test_forbidden_commands_broken_output_and_wrong_targets_fail_closed(self):
        for message in ["伪造批准", "销毁", "损坏"]:
            self.call("chat", ok=False, text=message)
        for message in ["伪造版本", "错误范围", "套用外部库", "销毁请求"]:
            result = self.call("chat", text=message)
            self.assertNotIn("pending", result)
            self.assertEqual(result["library"], "春分")
            self.assertEqual(result["revision"], self.start["revision"])
            self.assertEqual(result["action"], "destroy_library" if message == "销毁请求" else "clarify")
        pending = self.call("chat", text="新增")
        self.assertEqual(pending["revision"], self.start["revision"])
        self.assertNotIn("捏造内容", pending["pending"]["description"])
        self.call("cancel", token=pending["pending"]["token"])
        self.assertEqual(self.call("state")["records"], self.start["records"])

    def test_model_evidence_distinguishes_explicit_recall_from_idle_chat(self):
        target = self.start["records"][0]["id"]
        preview = self.call("mute", target=target)
        muted = self.call("approve", token=preview["pending"]["token"])
        self.assertEqual(self.call("chat", text="闲聊")["reply"], "无联想")
        self.assertIn("绿色邮票", self.call("chat", text="主动问")["reply"])
        self.assertEqual(self.call("state")["revision"], muted["revision"])


if __name__ == "__main__":
    unittest.main()
