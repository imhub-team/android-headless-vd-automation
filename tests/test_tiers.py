from __future__ import annotations

import unittest

from farm.config import Config
from farm.tiers import HealthSample, Tier, allowed_kinds, decide_tier


class TierDecisionTest(unittest.TestCase):
    def setUp(self):
        self.cfg = Config.from_dict()

    def tier(self, temp=30.0, mem=50.0, lag=0.0):
        return decide_tier(HealthSample(temp, mem, lag), self.cfg)

    def test_cool_and_idle_is_full(self):
        self.assertIs(self.tier(37.0, 70.0, 100.0).tier, Tier.FULL)

    def test_boundary_equal_to_full_limit_stays_full(self):
        self.assertIs(self.tier(38.0, 78.0, 250.0).tier, Tier.FULL)

    def test_hot_goes_safe(self):
        decision = self.tier(40.0, 60.0)
        self.assertIs(decision.tier, Tier.SAFE)
        self.assertTrue(any(reason.startswith("temp_over_full") for reason in decision.reasons))

    def test_busy_memory_goes_safe(self):
        decision = self.tier(35.0, 85.0)
        self.assertIs(decision.tier, Tier.SAFE)
        self.assertTrue(any(reason.startswith("mem_over_full") for reason in decision.reasons))

    def test_lag_goes_safe(self):
        self.assertIs(self.tier(35.0, 60.0, 500.0).tier, Tier.SAFE)

    def test_over_safe_temp_pauses(self):
        decision = self.tier(44.0, 60.0)
        self.assertIs(decision.tier, Tier.PAUSE)
        self.assertIn("temp_over_safe:44.0>43.0", decision.reasons)

    def test_over_safe_memory_pauses(self):
        self.assertIs(self.tier(35.0, 95.0).tier, Tier.PAUSE)

    def test_over_safe_lag_pauses(self):
        self.assertIs(self.tier(35.0, 60.0, 1200.0).tier, Tier.PAUSE)

    def test_thresholds_are_configurable(self):
        cfg = Config.from_dict(
            {
                "tiers": {
                    "full": {"max_temp_c": 30.0, "max_mem_pct": 50.0, "max_lag_ms": 50.0},
                    "safe": {"max_temp_c": 35.0, "max_mem_pct": 70.0, "max_lag_ms": 100.0},
                }
            }
        )
        self.assertIs(decide_tier(HealthSample(36.0, 50.0), cfg).tier, Tier.PAUSE)
        self.assertIs(decide_tier(HealthSample(31.0, 50.0), cfg).tier, Tier.SAFE)
        self.assertIs(decide_tier(HealthSample(29.0, 40.0), cfg).tier, Tier.FULL)

    def test_safe_threshold_lower_than_full_is_rejected(self):
        cfg = Config.from_dict({"tiers": {"safe": {"max_temp_c": 30.0}}})
        with self.assertRaises(ValueError):
            decide_tier(HealthSample(25.0, 50.0), cfg)

    def test_invalid_sample_rejected(self):
        with self.assertRaises(ValueError):
            HealthSample(10.0, 101.0)

    def test_safe_kinds_exclude_rewarded_ad(self):
        safe = allowed_kinds(Tier.SAFE)
        self.assertIn("watch_video", safe)
        self.assertIn("open_chest", safe)
        self.assertIn("sign_in", safe)
        self.assertIn("close_popup", safe)
        self.assertNotIn("rewarded_ad", safe)
        self.assertIn("rewarded_ad", allowed_kinds(Tier.FULL))
        self.assertEqual(allowed_kinds(Tier.PAUSE), frozenset())


if __name__ == "__main__":
    unittest.main()
