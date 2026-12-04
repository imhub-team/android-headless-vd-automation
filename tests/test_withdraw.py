from __future__ import annotations

import unittest

from farm.config import Config
from farm.withdraw import WithdrawMode, classify_result, plan_withdraw


class WithdrawPlanTest(unittest.TestCase):
    def test_remind_only_never_auto_withdraws(self):
        cfg = Config.from_dict({"withdraw": {"mode": "remind_only"}})
        decision = plan_withdraw(5.0, cfg)
        self.assertEqual(decision.action, "remind")
        self.assertEqual(decision.amount, 5.0)

    def test_auto_mode_respects_daily_cap(self):
        cfg = Config.from_dict(
            {"withdraw": {"mode": "daily_small_auto", "daily_small_amount_max": 1.0}}
        )
        decision = plan_withdraw(5.0, cfg, day_total=0.6)
        self.assertEqual(decision.action, "auto_withdraw")
        self.assertEqual(decision.amount, 0.4)

    def test_auto_mode_cap_reached_falls_back_to_remind(self):
        cfg = Config.from_dict(
            {"withdraw": {"mode": "daily_small_auto", "daily_small_amount_max": 1.0}}
        )
        decision = plan_withdraw(5.0, cfg, day_total=1.0)
        self.assertEqual(decision.action, "remind")

    def test_low_balance_noop(self):
        cfg = Config.from_dict({"withdraw": {"min_remind_amount": 0.3}})
        self.assertEqual(plan_withdraw(0.2, cfg).action, "noop")
        self.assertEqual(plan_withdraw(0.0, cfg).action, "noop")

    def test_unknown_mode_rejected(self):
        cfg = Config.from_dict({"withdraw": {"mode": "yolo"}})
        with self.assertRaises(ValueError):
            plan_withdraw(1.0, cfg)

    def test_mode_enum_values(self):
        self.assertEqual(WithdrawMode.REMIND_ONLY.value, "remind_only")
        self.assertEqual(WithdrawMode.DAILY_SMALL_AUTO.value, "daily_small_auto")


class WithdrawResultTest(unittest.TestCase):
    def setUp(self):
        self.cfg = Config.from_dict()

    def test_success(self):
        self.assertEqual(classify_result("success", self.cfg).action, "done")

    def test_face_requires_human_and_no_retry(self):
        result = classify_result("face", self.cfg)
        self.assertEqual(result.action, "blocked")
        self.assertTrue(result.need_human)

    def test_sms_and_risk_control_blocked(self):
        for outcome in ("sms", "risk_control", "captcha"):
            result = classify_result(outcome, self.cfg)
            self.assertEqual(result.action, "blocked", outcome)
            self.assertTrue(result.need_human, outcome)

    def test_partial_reason_still_blocked(self):
        self.assertEqual(classify_result("withdraw_face_required", self.cfg).action, "blocked")

    def test_network_failure_can_retry(self):
        result = classify_result("network_error", self.cfg)
        self.assertEqual(result.action, "retry")
        self.assertFalse(result.need_human)


if __name__ == "__main__":
    unittest.main()
