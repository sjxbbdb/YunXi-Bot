"""Exercise the real manager and the CLI without calling any model service."""
from datetime import timedelta
import json
import subprocess
from pathlib import Path
import tempfile
import threading
import unittest

from run import ACCEPTANCE, START, Workbench

TARGET = Path(__file__).resolve().parents[2] / "target"


class ManagerTests(unittest.TestCase):
    def setUp(self):
        ACCEPTANCE.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=ACCEPTANCE)
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.desk = Workbench(TARGET / "desk" / "tester", self.directory, threading.Event())
        self.addCleanup(self.desk.close)
        self.clock = START
        self.call("create", library="月光")

    def call(self, op, ok=True, **fields):
        result = self.desk.request(op, at=self.clock.isoformat(), **fields)
        self.assertEqual(result["ok"], ok, result.get("error"))
        return result

    def write(self, op, **fields):
        before = self.call("state")["revision"]
        proposal = self.call(op, **fields)
        self.assertEqual(proposal["revision"], before)
        self.assertTrue(proposal["pending"]["description"])
        token = proposal["pending"]["token"]
        result = self.call("approve", token=token)
        self.assertNotEqual(result["revision"], before)
        self.assertEqual(result["action"], op)
        self.call("approve", ok=False, token=token)
        return result

    def test_manual_lifecycle_and_isolation(self):
        self.call("create", library="../访客", ok=False)
        self.call("create", library="月光", ok=False)
        row = self.write("add", text="青苔桥下见面")["records"][0]
        self.write("append", target=row["id"], text="带上柚子")
        final = self.write("revise", target=row["id"], text="青苔桥上见面")
        other = next(x for x in final["records"] if "桥上" in x["text"])
        self.assertEqual(row["number"], other["number"])
        self.assertNotEqual(row["id"], other["id"])
        self.call("trash", target=row["id"], ok=False)
        self.assertIn("桥下", self.call("history", target=other["id"])["output"])
        self.assertIn("桥上", self.call("search", text="青苔桥")["output"])
        self.assertEqual(self.write("trash", target=other["id"])["bin"],
                         [{**other, "trashedAt": self.clock.isoformat()}])
        self.assertNotIn("桥上", self.call("search", text="青苔桥")["output"])
        self.assertIn(other, self.write("restore", target=other["id"])["records"])
        self.assertFalse(self.call("create", library="海风")["records"])
        self.call("destroy", library="海风", confirm="海风", ok=False)
        self.assertEqual(self.call("state")["library"], "海风")
        self.assertEqual(len(self.call("switch", library="月光")["records"]), 2)

    def test_approval_is_one_shot_and_stale_previews_cannot_commit(self):
        initial = self.call("state")
        token = self.call("add", text="周二观星")["pending"]["token"]
        self.call("switch", library="月光", ok=False)
        self.call("approve", token="invalid", ok=False)
        self.assertEqual(self.call("cancel", token=token)["revision"], initial["revision"])
        self.call("approve", token=token, ok=False)
        token = self.call("add", text="周三观星")["pending"]["token"]
        subprocess.run([TARGET / "release" / "memory-net", self.directory / "月光.mem",
                        "--at", self.clock.isoformat(), "add", "new", "另一个窗口的记录"],
                       check=True, capture_output=True)
        self.call("approve", token=token, ok=False)
        self.assertEqual([r["text"] for r in self.call("state")["records"]], ["另一个窗口的记录"])

    def test_eligibility_in_time_and_suppression(self):
        row = self.write("add", text="芙蕖灯放在河岸")["records"][0]
        target = row["id"]
        self.write("pin", target=target)
        self.assertIn("芙蕖灯", self.call("ambient", text="芙蕖灯")["output"])
        self.write("mute", target=target)
        self.assertNotIn("芙蕖灯", self.call("ambient", text="芙蕖灯")["output"])
        self.assertIn("芙蕖灯", self.call("search", text="芙蕖灯")["output"])
        self.write("unmute", target=target)
        self.write("unpin", target=target)
        due = self.clock + timedelta(days=3)
        self.write("expire", target=target, text=due.isoformat())
        self.clock = due
        self.assertEqual(self.call("state")["expired"], [row])
        self.assertNotIn("芙蕖灯", self.call("search", text="芙蕖灯")["output"])
        self.assertIn("芙蕖灯", self.call("history", target=target)["output"])
        self.assertEqual(self.write("renew", target=target)["records"], [row])
        self.write("confirm", target=target)
        self.clock += timedelta(days=100)
        self.assertNotIn("芙蕖灯", self.call("ambient", text="芙蕖灯")["output"])
        self.assertIn("芙蕖灯", self.call("search", text="芙蕖灯")["output"])

    def test_redaction_retires_only_the_requested_part(self):
        target = self.write("add", text="取雨伞，橙色卡扣，走南门")["records"][0]["id"]
        self.call("redact", target=target, text="别的东西", ok=False)
        result = self.write("redact", target=target, text="橙色卡扣")
        self.assertEqual([r["text"] for r in result["records"]], ["取雨伞，", "，走南门"])
        self.assertFalse(result["bin"])
        self.assertNotIn("橙色卡扣", self.call("search", text="取雨伞")["output"])

    def test_adapter_choices_are_closed_and_credentials_are_not_returned(self):
        fake = "example-for-offline-test-only"
        self.call("configure", provider="untrusted", model="test", ok=False)
        self.call("configure", provider="openai", model="https://example.invalid", ok=False)
        for provider, model in [("deepseek", "deepseek-flash"), ("openai", "gpt-6.2-sol")]:
            result = self.call("configure", provider=provider, model=model, key=fake)
            self.assertEqual((result["provider"], result["model"]), (provider, model))
            self.assertTrue(result["ready"])
            self.assertNotIn(fake, json.dumps(result))
        self.assertTrue(all(fake.encode() not in f.read_bytes() for f in self.directory.iterdir() if f.is_file()))


if __name__ == "__main__":
    unittest.main()
