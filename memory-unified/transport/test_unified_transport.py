import json
import subprocess
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

import unified_transport as transport


def completed(content=None):
    if content is None:
        content = [{"type": "output_text", "text": '{"reply":"合成样本"}'}]
    return {"status": 200, "body": {"status": "completed", "output": [
        {"type": "reasoning"},
        {"type": "message", "role": "assistant", "status": "completed", "content": content},
    ]}}


def packet_result(packet):
    return subprocess.CompletedProcess([], 0, (json.dumps(packet) + "\n").encode())


class TransportTests(unittest.TestCase):
    def setUp(self):
        # The subprocess is mocked, but the transport still validates its executable.
        # Exercise that check without requiring a real Keychain client.
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        executable = transport.Path(directory.name) / "YunXiOpenAI"
        executable.write_text("#!/bin/sh\nexit 1\n")
        executable.chmod(0o700)
        helper = patch.object(transport, "_HELPER", executable)
        helper.start()
        self.addCleanup(helper.stop)
        self.cloud = transport.Cloud(effort="low")
        mock_run = patch.object(
            transport.subprocess, "run", return_value=packet_result(completed())
        )
        self.run = mock_run.start()
        self.addCleanup(mock_run.stop)

    def test_route_review_reply_each_exchanges_once_and_validates(self):
        for phase in ("route", "review", "reply"):
            self.run.reset_mock()
            with patch.dict(transport.os.environ, {"TEST_UNRELATED_SECRET": "synthetic"}):
                answer = self.cloud(phase, "返回 JSON", {"text": "合成输入"}, lambda d: {"output": d["reply"]})
            self.assertEqual(answer, {"output": "合成样本"})
            self.run.assert_called_once()
            (argv,), kwargs = self.run.call_args
            self.assertEqual(argv, [transport._HELPER, "--session"])
            self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
            self.assertNotIn("TEST_UNRELATED_SECRET", kwargs["env"])
            request = json.loads(kwargs["input"])
            self.assertEqual(kwargs["input"].count(b"\n"), 1)
            self.assertEqual(request["reasoning"], {"effort": "low"})
            self.assertIs(request["store"], False)
            self.assertNotIn("authorize", request)
            self.assertEqual(request["text"], {"format": {"type": "json_object"}})
            self.assertEqual(json.loads(request["input"].split("\n", 1)[1]), {"text": "合成输入"})

    def test_invalid_request_is_never_sent(self):
        for phase, data, validator in (
            ("tool", {}, dict), ("reply", {}, None), ("reply", float("nan"), dict)
        ):
            with self.assertRaises(transport.TransportError):
                self.cloud(phase, "测试", data, validator)
        self.run.assert_not_called()

    def test_keychain_network_http_and_incomplete_fail_without_retry(self):
        cases = (
            ({"blocked": True}, "silent Keychain"),
            ({"failure": "timeout"}, "timed out"),
            ({"failure": "network"}, "network"),
            ({"status": 429, "wait": "1", "body": {"sensitive": "marker"}}, "HTTP 429"),
            ({"status": 200, "body": {"status": "incomplete"}}, "did not complete"),
        )
        for packet, error in cases:
            with self.subTest(packet=packet):
                self.run.reset_mock()
                self.run.return_value = packet_result(packet)
                with self.assertRaisesRegex(transport.TransportError, error):
                    self.cloud("route", "测试", {}, dict)
                self.run.assert_called_once()

    def test_refusal_double_frames_duplicate_keys_and_nonfinite_are_rejected(self):
        examples = [
            packet_result(completed([{"type": "refusal", "refusal": "synthetic"}])).stdout,
            b"{}\n{}\n",
            packet_result(completed([{"type": "output_text", "text": '{"x":1,"x":2}'}])).stdout,
            packet_result(completed([{"type": "output_text", "text": '{"x":1e999}'}])).stdout,
        ]
        for example in examples:
            with self.subTest():
                self.run.reset_mock()
                self.run.return_value = subprocess.CompletedProcess([], 0, example)
                with self.assertRaises(transport.TransportError):
                    self.cloud("reply", "测试", {}, dict)
                self.run.assert_called_once()

    def test_validator_failure_cannot_echo_payload(self):
        def invalid(_):
            raise ValueError("sensitive marker")

        with self.assertRaisesRegex(transport.TransportError, "caller validation") as err:
            self.cloud("review", "测试", {}, invalid)
        self.assertNotIn("sensitive marker", str(err.exception))
        self.assertTrue(err.exception.__suppress_context__)
        self.run.assert_called_once()

    def test_child_timeout_and_missing_binary(self):
        self.run.side_effect = subprocess.TimeoutExpired("helper", 1)
        with self.assertRaisesRegex(transport.TransportError, "helper timed out"):
            self.cloud("route", "测试", {}, dict)
        self.run.assert_called_once()
        self.run.reset_mock()
        with patch.object(transport, "_HELPER", transport.Path("/does-not-exist")):
            with self.assertRaisesRegex(transport.TransportError, "executable is unavailable"):
                self.cloud("route", "测试", {}, dict)
        self.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
