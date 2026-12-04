from __future__ import annotations

import unittest
from datetime import datetime

from farm.device import ScreenKind, ScreenState
from farm.events import (
    APP_PAUSED,
    BLOCKED_EXTERNAL_INTENT,
    NEED_HUMAN,
    REJECTED_NOT_IN_WHITELIST,
    SKIPPED_APP_PAUSED,
    SKIPPED_TIER_RESTRICTED,
    SKIPPED_UNKNOWN_UI,
    TIER_PAUSE,
    TIER_RESUMED,
    WITHDRAW_BLOCKED,
)
from farm.executor import MachineIdError
from farm.tiers import HealthSample

from .helpers import HealthScript, healthy, make_executor


class ExecutorFullTierTest(unittest.TestCase):
    def test_full_tier_runs_every_whitelisted_task(self):
        executor, device, events, _ = make_executor()
        result = executor.run_shift("001")
        self.assertEqual(result.shift, "morning")
        self.assertEqual(result.tier, "full")
        self.assertEqual(len(result.executed), 6)
        self.assertEqual(result.coins, 1800)
        # 余额为 0 时提现只记账不点击，所以实际点击 5 条
        self.assertEqual(len(device.performed), 5)
        self.assertEqual(events.count("task_done"), 5)  # 提现任务不计金币，但算完成
        self.assertEqual(events.count(NEED_HUMAN), 0)

    def test_outside_shift_does_nothing(self):
        executor, device, _, _ = make_executor(now=datetime(2026, 12, 4, 12, 0, 0))
        result = executor.run_shift("001")
        self.assertIsNone(result.shift)
        self.assertEqual(result.note, "outside_shift")
        self.assertEqual(device.performed, [])


class ExecutorSafeTierTest(unittest.TestCase):
    def test_safe_tier_skips_rewarded_ad_and_withdraw(self):
        executor, device, events, _ = make_executor(
            health=HealthScript([HealthSample(40.0, 60.0, 100.0)])
        )
        result = executor.run_shift("001")
        self.assertEqual(result.tier, "safe")
        self.assertNotIn("dy_rewarded_ad", result.executed)
        self.assertNotIn("dy_withdraw", result.executed)
        self.assertIn("dy_watch_video", result.executed)
        self.assertIn("dy_sign_in", result.executed)
        self.assertIn("dy_open_chest", result.executed)
        self.assertIn("dy_close_popup", result.executed)
        self.assertEqual(events.count(SKIPPED_TIER_RESTRICTED), 2)
        self.assertEqual(len(device.performed), 4)


class ExecutorPauseTierTest(unittest.TestCase):
    def test_pause_suspends_then_resumes_and_continues(self):
        health = HealthScript(
            [
                HealthSample(45.0, 60.0),
                HealthSample(45.0, 60.0),
                HealthSample(45.0, 60.0),
                HealthSample(30.0, 50.0),
            ]
        )
        executor, device, events, clock = make_executor(
            health=health,
            cfg_overrides={"tiers": {"pause_cooldown_sec": 1, "pause_max_resume_checks": 3}},
        )
        result = executor.run_shift("001")
        self.assertEqual(result.paused_count, 1)
        self.assertTrue(result.resumed)
        self.assertEqual(device.suspend_count, 1)
        self.assertEqual(device.resume_count, 1)
        self.assertEqual(events.count(TIER_PAUSE), 1)
        self.assertEqual(events.count(TIER_RESUMED), 1)
        self.assertEqual(clock.slept, [1, 1, 1])
        self.assertEqual(len(result.executed), 6)

    def test_pause_timeout_alerts_human(self):
        executor, device, events, _ = make_executor(
            health=HealthScript([HealthSample(45.0, 60.0)]),
            cfg_overrides={"tiers": {"pause_cooldown_sec": 1, "pause_max_resume_checks": 2}},
        )
        result = executor.run_shift("001")
        self.assertEqual(result.note, "pause_timeout")
        self.assertEqual(result.executed, [])
        self.assertEqual(device.performed, [])
        alerts = events.needs_human()
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].machine_id, "001")
        self.assertEqual(alerts[0].detail["reason"], "pause_timeout")


class ExecutorGuardTest(unittest.TestCase):
    def test_unknown_ui_is_skipped_never_clicked(self):
        screens = {"douyin": [ScreenState("douyin", ScreenKind.UNKNOWN, label="弹窗?")]}
        executor, device, events, _ = make_executor(screens=screens)
        result = executor.run_shift("001")
        self.assertEqual(events.count(SKIPPED_UNKNOWN_UI), 1)
        self.assertNotIn("dy_sign_in", device.performed)
        self.assertNotIn("dy_sign_in", result.executed)
        self.assertEqual(len(result.executed), 5)

    def test_captcha_pauses_app_and_alerts_with_machine_id(self):
        screens = {"douyin": [ScreenState("douyin", ScreenKind.CAPTCHA, label="滑块验证")]}
        executor, device, events, _ = make_executor(screens=screens)
        result = executor.run_shift("007")
        alerts = events.needs_human()
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].machine_id, "007")
        self.assertEqual(alerts[0].detail["reason"], "captcha")
        self.assertEqual(events.count(APP_PAUSED), 1)
        self.assertIn("douyin", device.closed)
        self.assertEqual(result.executed, [])
        self.assertEqual(events.count(SKIPPED_APP_PAUSED), 5)

    def test_face_verification_pauses_app(self):
        screens = {"douyin": [ScreenState("douyin", ScreenKind.FACE)]}
        executor, _, events, _ = make_executor(screens=screens)
        executor.run_shift("001")
        self.assertEqual(events.needs_human()[0].detail["reason"], "face")

    def test_login_lost_pauses_app(self):
        screens = {"douyin": [ScreenState("douyin", ScreenKind.LOGIN_LOST)]}
        executor, _, events, _ = make_executor(screens=screens)
        executor.run_shift("001")
        self.assertEqual(events.needs_human()[0].detail["reason"], "login_lost")

    def test_external_intent_is_blocked_and_never_launched(self):
        screens = {
            "douyin": [
                ScreenState(
                    "douyin",
                    ScreenKind.EXTERNAL_INTENT,
                    external_intent="market://details?id=com.example.ad",
                )
            ]
        }
        executor, device, events, _ = make_executor(screens=screens)
        result = executor.run_shift("001")
        blocked = events.filter(event_type=BLOCKED_EXTERNAL_INTENT)
        self.assertEqual(len(blocked), 1)
        self.assertEqual(blocked[0].detail["target"], "market://details?id=com.example.ad")
        self.assertEqual(device.external_launches, [])
        self.assertNotIn("dy_sign_in", device.performed)
        self.assertIn("blocked_external_intent", [s["reason"] for s in result.skipped])

    def test_whitelist_outside_request_rejected_and_logged(self):
        executor, _, events, _ = make_executor()
        decision = executor.authorize_request("001", "douyin", "dy_not_in_list")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "not_in_whitelist")
        rejected = events.filter(event_type=REJECTED_NOT_IN_WHITELIST)
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0].machine_id, "001")
        self.assertEqual(rejected[0].task_id, "dy_not_in_list")

    def test_whitelisted_request_allowed(self):
        executor, _, events, _ = make_executor()
        decision = executor.authorize_request("001", "douyin", "dy_sign_in")
        self.assertTrue(decision.allowed)
        self.assertEqual(events.count(REJECTED_NOT_IN_WHITELIST), 0)

    def test_machine_000_is_probe_only(self):
        executor, _, _, _ = make_executor()
        with self.assertRaises(MachineIdError):
            executor.run_shift("000")

    def test_machine_101_rejected(self):
        executor, _, _, _ = make_executor()
        with self.assertRaises(MachineIdError):
            executor.run_shift("101")

    def test_machine_id_must_be_three_digits(self):
        executor, _, _, _ = make_executor()
        with self.assertRaises(MachineIdError):
            executor.run_shift("1")


class ExecutorWithdrawTest(unittest.TestCase):
    def test_remind_only_mode_never_clicks_withdraw(self):
        executor, device, events, _ = make_executor(
            balances={"douyin": 3.5},
            cfg_overrides={"withdraw": {"mode": "remind_only"}},
        )
        executor.run_shift("001")
        self.assertNotIn("dy_withdraw", device.performed)
        self.assertEqual(events.count("withdraw_remind"), 1)

    def test_auto_small_amount_withdraw_done(self):
        executor, device, events, _ = make_executor(
            balances={"douyin": 3.5},
            cfg_overrides={"withdraw": {"mode": "daily_small_auto"}},
        )
        executor.run_shift("001")
        self.assertIn("dy_withdraw", device.performed)
        self.assertEqual(events.count("withdraw_done"), 1)

    def test_withdraw_face_risk_stops_and_alerts_without_retry(self):
        executor, device, events, _ = make_executor(
            balances={"douyin": 3.5},
            cfg_overrides={"withdraw": {"mode": "daily_small_auto"}},
        )
        device.withdraw_outcomes = ["face"]
        result = executor.run_shift("001")
        self.assertIn("dy_withdraw", device.performed)
        self.assertNotIn("dy_withdraw", result.executed)
        self.assertEqual(events.count(WITHDRAW_BLOCKED), 1)
        alerts = events.needs_human()
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].detail["reason"], "withdraw_risk:face")
        self.assertIn("douyin", device.closed)
        # 不重试：只点了一次
        self.assertEqual(device.performed.count("dy_withdraw"), 1)


if __name__ == "__main__":
    unittest.main()
