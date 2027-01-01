import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "openai-reset-checker"))
from scripts import usage


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now().astimezone().replace(hour=14, minute=0, second=0, microsecond=0)
        self.before = self.now - timedelta(minutes=7)
        self.after = self.now - timedelta(minutes=2)
        self.deadline = int((self.now + timedelta(days=2)).timestamp())
        self.next = int((self.now + timedelta(days=7)).timestamp())
        self.live = usage.windows({"rateLimits": {"primary": {
            "windowDurationMins": 10080, "usedPercent": 0, "resetsAt": self.next,
        }}})
        self.old = self.event(self.before, 28, self.deadline)
        self.new = self.event(self.after, 0, self.next)

    def event(self, at, used, deadline, plan="standard", minutes=10080, bucket="codex", name="primary"):
        limits = {"limit_id": bucket, "plan_type": plan, name: {
            "used_percent": used, "resets_at": deadline, "window_minutes": minutes}}
        body = {"timestamp": at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                "type": "event_msg", "payload": {"type": "token_count", "rate_limits": limits}}
        return json.dumps(body).encode() + b"\n"

    def check_rows(self, *lines):
        stream = io.BytesIO(b"".join(lines))
        return usage.compare(self.live, self.now, usage.usage_events(stream))

    def test_early_increase_uses_last_before_and_first_after(self):
        result = self.check_rows(self.event(self.before-timedelta(minutes=1), 28, self.deadline),
                                 self.old, self.new, self.event(self.now, 0, self.next+3))
        delta, = result["earlyIncreases"]
        self.assertEqual(delta["beforePercent"], 72)
        self.assertEqual(delta["afterPercent"], 100)
        self.assertEqual(datetime.fromisoformat(delta["from"]), self.before)
        self.assertEqual(datetime.fromisoformat(delta["to"]), self.after)
        self.assertEqual(result["comparableReadings"], [])

    def test_spending_after_refill_preserves_evidence(self):
        self.live[0]["remainingPercent"] = 93
        self.assertEqual(len(self.check_rows(self.old, self.new)["earlyIncreases"]), 1)

    def test_partial_increase_and_secondary_window(self):
        self.live[0].update(window="secondary", remainingPercent=89)
        a = self.event(self.before, 38, self.deadline, name="secondary")
        b = self.event(self.after, 11, self.next, name="secondary")
        delta, = self.check_rows(a, b)["earlyIncreases"]
        self.assertEqual(delta["afterPercent"], 89)
        self.assertEqual(delta["window"], "secondary")

    def test_no_refill_from_one_reading_or_deadline_alone(self):
        for rows in [(self.new,), (self.event(self.before, 0, self.deadline), self.new)]:
            result = self.check_rows(*rows)
            self.assertEqual(result["earlyIncreases"], [])
            self.assertEqual(result["comparableReadings"][0]["remainingPercent"], 100)

    def test_usage_across_normal_rollover_is_inconclusive(self):
        for shift in [-1, 0]:
            old = self.event(self.before, 40, int(self.after.timestamp())+shift)
            self.assertFalse(self.check_rows(old, self.new)["earlyIncreases"])

    def test_mismatches_and_invalid_events_fail_closed(self):
        for old in [self.event(self.before, 21, self.deadline, minutes=300),
                    self.event(self.before, 21, self.deadline, bucket="other"),
                    self.event(self.before, 21, self.deadline, plan="different"),
                    self.event(self.before, 21, self.deadline, name="secondary"),
                    self.event(self.before, 21, 10**50),
                    self.event(self.before, True, self.deadline),
                    self.event(self.before - timedelta(days=1), 21, self.deadline),
                    self.event(self.now + timedelta(days=1), 21, self.deadline),
                    self.old.replace(b"event_msg", b"response_item")]:
            with self.subTest(old=old):
                self.assertFalse(self.check_rows(old, self.new)["earlyIncreases"])

    def test_live_window_must_correspond_to_session(self):
        self.live[0]["scheduledRefresh"] = usage.local_time(self.next - 1000)
        self.assertFalse(self.check_rows(self.old, self.new)["earlyIncreases"])

    def test_logs_ignore_tools_private_messages_partial_and_oversized_rows(self):
        stream = [b"not json\n", self.old.replace(b"event_msg", b"response_item"),
                  b'{"type":"event_msg","payload":{"type":"user_message","text":"private"}}\n',
                  b"q"*65536 + self.old, self.new, self.old.rstrip()]
        self.assertFalse(self.check_rows(*stream)["earlyIncreases"])
        out = self.check_rows(*stream[:4], self.old, self.new)
        self.assertEqual(len(out["earlyIncreases"]), 1)
        self.assertNotIn("private", json.dumps(out))

    def test_scope_is_one_exact_current_thread(self):
        with tempfile.TemporaryDirectory() as directory:
            uid = UUID("018cc251-f400-7000-a000-000000000001")
            home = Path(directory)
            day = datetime.fromtimestamp((uid.int >> 80)/1000, timezone.utc).date()
            folder = home / "sessions" / (day - timedelta(days=1)).strftime("%Y/%m/%d")
            folder.mkdir(parents=True)
            exact = folder / f"rollout-local-{uid}.jsonl"
            (folder / "rollout-other.jsonl").write_bytes(self.old)
            with patch.dict(os.environ, {"CODEX_HOME": directory, "CODEX_THREAD_ID": str(uid)}):
                self.assertIsNone(usage.active_rollout())
                exact.write_bytes(self.new)
                self.assertEqual(usage.active_rollout(), exact.resolve())
                (folder / f"rollout-ambiguous-{uid}.jsonl").write_bytes(self.new)
                self.assertIsNone(usage.active_rollout())
            for bad in ["", "*", "../bad", "f"*36]:
                with patch.dict(os.environ, {"CODEX_HOME": directory, "CODEX_THREAD_ID": bad}):
                    self.assertIsNone(usage.active_rollout())

    def test_current_only_never_opens_session_and_missing_log_keeps_balance(self):
        with patch.object(usage, "read_usage", return_value=self.live):
            with patch.object(usage, "active_rollout", side_effect=OSError("private")) as p:
                self.assertEqual(usage.check(current_only=True)["codex"], self.live)
                p.assert_not_called()
                result = usage.check()
                self.assertEqual(set(result), {"checkedAt", "codex"})
                self.assertNotIn("private", json.dumps(result))
