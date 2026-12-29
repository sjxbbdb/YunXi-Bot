"""The chosen model and reasoning effort must reach every call, including on retries."""
import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from run import ACCEPTANCE, START, Workbench
from test_dialog_guards import TARGET

FIXTURE = r'''
import sys, json
from pathlib import Path
if sys.argv[1:] == ["--available"]:
    print("available")
    sys.exit()
assert sys.argv[1:] == ["--session"]
for n, line in enumerate(sys.stdin):
    q = json.loads(line)
    with Path(__file__).with_name("seen").open("a") as f:
        print(json.dumps([q["provider"], q["model"], q["effort"]]), file=f)
    if q["model"] == "unavailable":
        print(json.dumps({"serviceError": "HTTP 429 · rate_limit_exceeded"}), flush=True)
        continue
    payload = json.loads(q["input"].partition("\n")[2])
    answer = {"reply": "知道了"} if "evidence" in payload else {"op": "ambient", "query": "天气"}
    print(json.dumps({"answer": answer, "model": q["model"], "usage": {"input_tokens": 50, "output_tokens": 6}}), flush=True)
'''


class ModelPickerTests(unittest.TestCase):
    def setUp(self):
        ACCEPTANCE.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=ACCEPTANCE)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        desk = root / "lab/target/desk"
        desk.mkdir(parents=True)
        (desk.parent / "release").symlink_to(TARGET / "release")
        shutil.copy2(TARGET / "desk/tester", desk / "tester")
        (desk / "cloud").write_text(f"#!{sys.executable}\n" + FIXTURE)
        (desk / "cloud").chmod(0o700)
        self.seen = desk / "seen"
        data = root / "data/acceptance/empty"
        data.mkdir(parents=True)
        self.app = Workbench(desk / "tester", data, threading.Event())
        self.addCleanup(self.app.close)
        self.start = self.call("create", library="模拟")

    def call(self, op, success=True, **kw):
        r = self.app.request(op, at=START.isoformat(), **kw)
        self.assertEqual(r["ok"], success, r.get("error"))
        return r

    def test_every_call_uses_selection_and_switch_keeps_same_library(self):
        chosen = [("openai", "gpt-6.2-sol", "low"), ("openai", "gpt-6.3-astra", "high"),
                  ("deepseek", "deepseek-flash", "max"), ("openai", "custom", "default")]
        self.assertTrue(self.start["modelCatalog"])
        self.assertFalse(self.start["providerReady"]["deepseek"])
        for p, m, effort in chosen:
            key = "fake-offline-provision" if p == "deepseek" else ""
            s = self.call("configure", provider=p, model=m, effort=effort, key=key)
            self.assertTrue(s["ready"])
            self.assertEqual(s["effort"], effort)
            self.assertNotIn("fake-offline-provision", str(s))
            r = self.call("chat", text="天气真好")
            self.assertEqual(r["revision"], self.start["revision"])
            self.assertEqual(r["usage"]["calls"], 2)
            self.assertEqual((r["servedProvider"], r["servedModel"], r["servedEffort"]), (p, m, effort))
        self.assertEqual([json.loads(v) for v in self.seen.read_text().splitlines()],
                         [list(c) for c in chosen for _ in range(2)])

    def test_invalid_effort_cannot_mutate_configuration_or_interrupt_a_preview(self):
        for p, m, e in [("openai", "gpt-6.2-sol", "none"), ("openai", "custom", "high"),
                        ("deepseek", "deepseek-flash", "medium"), ("codex", "gpt-6.2-sol", "bad")]:
            self.call("configure", False, model=m, provider=p, effort=e)
        self.assertEqual(self.call("state")["effort"], "default")
        token = self.call("add", text="樱桃是红色的")["pending"]["token"]
        self.call("configure", False, model="gpt-6.2-sol", provider="openai", effort="high")
        self.assertEqual(self.call("state")["effort"], "default")
        self.assertEqual(self.call("approve", token=token)["records"][0]["text"], "樱桃是红色的")
