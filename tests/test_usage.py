import io
import json
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "openai-reset-checker"))
from scripts import usage


class UsageTests(unittest.TestCase):
    def test_separate_windows_and_ignore_unrelated_buckets(self):
        result = {"rateLimitsByLimitId": {
            "other": {"primary": {"usedPercent": 99}},
            "codex": {
                "primary": {"usedPercent": 11, "windowDurationMins": 300, "resetsAt": 1800000000},
                "secondary": {"usedPercent": 0, "windowDurationMins": 10080},
                "credits": {"id": "private"},
            }
        }}
        rows = usage.windows(result)
        self.assertEqual([(r["minutes"], r["remainingPercent"]) for r in rows], [(300, 89), (10080, 100)])
        self.assertEqual(datetime.fromisoformat(rows[0]["scheduledRefresh"]).timestamp(), 1800000000)
        self.assertIsNone(rows[1]["scheduledRefresh"])
        self.assertNotIn("private", json.dumps(rows))

    def test_unknown_is_not_a_full_refill(self):
        for value in (None, True, -1, 120, "0", float("nan")):
            self.assertEqual(usage.windows({"rateLimits": {"primary": {"usedPercent": value}}}), [])
        self.assertEqual(usage.windows({"rateLimitsByLimitId": {"other": {"primary": {"usedPercent": 0}}}}), [])
        self.assertEqual(usage.windows({"rateLimits": {"limitId": "other", "primary": {"usedPercent": 0}}}), [])
        self.assertEqual(usage.windows({"rateLimitsByLimitId": ["unexpected"]}), [])

    def test_server_timeout_closes_only_the_child_we_started(self):
        process = MagicMock()
        process.wait.side_effect = usage.subprocess.TimeoutExpired("codex app-server", 4)
        usage.stop_server(process)
        process.stdin.close.assert_called_once()
        process.wait.assert_called_once_with(timeout=4)
        process.kill.assert_called_once()

    @patch("scripts.usage.shutil.which", return_value=None)
    def test_no_cli(self, _):
        with self.assertRaises(RuntimeError):
            usage.read_usage()

    @patch("scripts.usage.shutil.which", return_value="codex")
    @patch("scripts.usage.subprocess.Popen")
    def test_read_only_protocol_and_old_response(self, popen, _):
        process = popen.return_value.__enter__.return_value
        process.stdin = MagicMock()
        process.stdout = io.BytesIO(
            b'{"id":1,"result":{}}\n{"method":"notice"}\n'
            b'{"id":2,"method":"server/request","params":{"ignore":"private"}}\n'
            b'{"id":2,"result":{"rateLimits":{"primary":{"usedPercent":17}}}}\n'
        )
        self.assertEqual(usage.read_usage()[0]["remainingPercent"], 83)
        methods = [json.loads(call.args[0])["method"] for call in process.stdin.write.call_args_list]
        self.assertEqual(methods, ["initialize", "initialized", "account/rateLimits/read"])
        process.kill.assert_not_called()

    @patch("scripts.usage.shutil.which", return_value="codex")
    @patch("scripts.usage.subprocess.Popen")
    def test_no_account_does_not_expose_server_error_or_start_login(self, popen, _):
        process = popen.return_value.__enter__.return_value
        process.stdout = io.BytesIO(b'{"id":1,"result":{}}\n{"id":2,"error":{"message":"private"}}\n')
        with self.assertRaisesRegex(RuntimeError, "^Codex usage unavailable$"):
            usage.read_usage()
        self.assertEqual(process.stdin.write.call_count, 3)
