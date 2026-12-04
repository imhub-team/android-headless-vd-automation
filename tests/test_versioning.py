from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from farm.config import Config
from farm.events import EventLog
from farm.versioning import (
    SemVer,
    VersionError,
    VersionManager,
    VersionMetrics,
)


def dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


class SemVerTest(unittest.TestCase):
    def test_parse_and_order(self):
        self.assertEqual(str(SemVer.parse("1.2.3")), "1.2.3")
        self.assertLess(SemVer.parse("1.0.9"), SemVer.parse("1.1.0"))

    def test_invalid_versions(self):
        for value in ("1.0", "1.0.0.0", "v1.0.0", "1.0.x", ""):
            with self.assertRaises(VersionError):
                SemVer.parse(value)


class VersionLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.cfg = Config.from_dict()
        self.events = EventLog()
        self.manager = VersionManager(
            VersionManager.bootstrap_state(), self.cfg, events=self.events
        )

    def _gray(self, version="1.0.1", at="2026-12-04T03:30:00", machine="001"):
        self.manager.propose(version, dt("2026-12-03T10:00:00"))
        self.manager.start_gray(version, machine, dt(at))
        return version

    def test_propose_must_increase_version(self):
        with self.assertRaises(VersionError):
            self.manager.propose("1.0.0", dt("2026-12-04T10:00:00"))
        with self.assertRaises(VersionError):
            self.manager.propose("2.0", dt("2026-12-04T10:00:00"))

    def test_gray_outside_night_window_rejected(self):
        self.manager.propose("1.0.1", dt("2026-12-03T10:00:00"))
        with self.assertRaisesRegex(VersionError, "outside_night_window"):
            self.manager.start_gray("1.0.1", "001", dt("2026-12-04T10:00:00"))

    def test_gray_accepts_one_machine_only(self):
        self._gray()
        record = self.manager.record("1.0.1")
        self.assertEqual(record.status, "gray")
        self.assertEqual(record.gray_machines, ["001"])

    def test_probe_machine_cannot_be_gray_target(self):
        self.manager.propose("1.0.1", dt("2026-12-03T10:00:00"))
        with self.assertRaisesRegex(VersionError, "invalid_machine"):
            self.manager.start_gray("1.0.1", "000", dt("2026-12-04T03:30:00"))

    def test_second_gray_version_rejected(self):
        self._gray("1.0.1")
        self.manager.propose("1.0.2", dt("2026-12-04T10:00:00"))
        with self.assertRaisesRegex(VersionError, "gray_in_progress"):
            self.manager.start_gray("1.0.2", "002", dt("2026-12-05T03:30:00"))

    def test_promote_before_24h_rejected(self):
        self._gray()
        with self.assertRaisesRegex(VersionError, "gray_too_short"):
            self.manager.promote("1.0.1", dt("2026-12-04T03:31:00"))

    def test_promote_outside_night_window_rejected(self):
        self._gray()
        with self.assertRaisesRegex(VersionError, "outside_night_window"):
            self.manager.promote("1.0.1", dt("2026-12-05T10:00:00"))

    def test_promote_after_24h_sets_current_and_previous(self):
        self._gray()
        self.manager.promote("1.0.1", dt("2026-12-05T03:30:00"))
        self.assertEqual(self.manager.current, "1.0.1")
        self.assertEqual(self.manager.previous, "1.0.0")
        self.assertEqual(self.manager.record("1.0.0").status, "superseded")
        self.assertEqual(self.manager.record("1.0.1").status, "full")
        self.assertEqual(self.events.count("version_promoted"), 1)

    def test_promote_after_48h_rejected(self):
        self._gray()
        with self.assertRaisesRegex(VersionError, "gray_expired"):
            self.manager.promote("1.0.1", dt("2026-12-06T03:30:00"))

    def test_promote_with_bad_metrics_rejected(self):
        self._gray()
        with self.assertRaisesRegex(VersionError, "metrics_failed"):
            self.manager.promote(
                "1.0.1",
                dt("2026-12-05T03:30:00"),
                metrics=VersionMetrics(revenue_drop_pct=40.0),
            )

    def test_evaluate_revenue_drop_rolls_back_to_previous(self):
        self._gray()
        self.manager.promote("1.0.1", dt("2026-12-05T03:30:00"))
        decision = self.manager.evaluate(
            VersionMetrics(revenue_drop_pct=30.0),
            dt("2026-12-05T04:00:00"),
        )
        self.assertTrue(decision.rolled_back)
        self.assertEqual(decision.version, "1.0.1")
        self.assertEqual(decision.restored, "1.0.0")
        self.assertEqual(self.manager.current, "1.0.0")
        self.assertEqual(self.manager.record("1.0.1").status, "rolled_back")
        self.assertEqual(self.events.count("version_rollback"), 1)

    def test_evaluate_screen_jump_rolls_back(self):
        self._gray()
        self.manager.promote("1.0.1", dt("2026-12-05T03:30:00"))
        decision = self.manager.evaluate(
            VersionMetrics(screen_jumps=1),
            dt("2026-12-05T05:00:00"),
        )
        self.assertTrue(decision.rolled_back)
        self.assertIn("screen_jump", decision.reasons[0])

    def test_evaluate_lag_rolls_back(self):
        self._gray()
        self.manager.promote("1.0.1", dt("2026-12-05T03:30:00"))
        decision = self.manager.evaluate(
            VersionMetrics(lag_ms=1000.0),
            dt("2026-12-05T05:00:00"),
        )
        self.assertTrue(decision.rolled_back)

    def test_evaluate_after_monitor_window_does_not_rollback(self):
        self._gray()
        self.manager.promote("1.0.1", dt("2026-12-05T03:30:00"))
        decision = self.manager.evaluate(
            VersionMetrics(revenue_drop_pct=99.0),
            dt("2026-12-07T03:31:00"),
        )
        self.assertFalse(decision.rolled_back)
        self.assertEqual(self.manager.current, "1.0.1")

    def test_gray_rollback_keeps_current(self):
        self._gray()
        decision = self.manager.rollback("收益下跌", dt("2026-12-04T08:00:00"))
        self.assertTrue(decision.rolled_back)
        self.assertEqual(decision.restored, "1.0.0")
        self.assertEqual(self.manager.current, "1.0.0")
        self.assertEqual(self.manager.record("1.0.1").status, "rolled_back")
        self.assertIsNone(self.manager.gray_version())

    def test_gray_timeout_rolls_back(self):
        self._gray()
        decision = self.manager.tick(dt("2026-12-06T03:30:00"))
        self.assertTrue(decision.rolled_back)
        self.assertEqual(decision.reasons, ("gray_timeout",))
        self.assertEqual(self.manager.current, "1.0.0")

    def test_gray_within_48h_not_timed_out(self):
        self._gray()
        decision = self.manager.tick(dt("2026-12-05T03:30:00"))
        self.assertFalse(decision.rolled_back)

    def test_rollback_requires_rollbackable_status(self):
        self.manager.propose("1.0.1", dt("2026-12-03T10:00:00"))
        with self.assertRaisesRegex(VersionError, "not_rollbackable"):
            self.manager.rollback("x", dt("2026-12-04T08:00:00"), version="1.0.1")

    def test_events_include_version_transitions(self):
        self._gray()
        self.manager.promote("1.0.1", dt("2026-12-05T03:30:00"))
        self.manager.rollback("manual", dt("2026-12-05T05:00:00"))
        self.assertEqual(self.events.count("version_candidate"), 1)
        self.assertEqual(self.events.count("version_gray"), 1)
        self.assertEqual(self.events.count("version_promoted"), 1)
        self.assertEqual(self.events.count("version_rollback"), 1)


class VersionConfigTest(unittest.TestCase):
    def test_night_window_can_wrap_midnight(self):
        cfg = Config.from_dict(
            {"version": {"night_window_start": "23:00", "night_window_end": "01:00"}}
        )
        manager = VersionManager(VersionManager.bootstrap_state(), cfg)
        self.assertTrue(manager.in_night_window(dt("2026-12-04T23:30:00")))
        self.assertTrue(manager.in_night_window(dt("2026-12-04T00:30:00")))
        self.assertFalse(manager.in_night_window(dt("2026-12-04T12:00:00")))

    def test_custom_night_window(self):
        cfg = Config.from_dict(
            {"version": {"night_window_start": "02:00", "night_window_end": "02:30"}}
        )
        manager = VersionManager(VersionManager.bootstrap_state(), cfg)
        self.assertFalse(manager.in_night_window(dt("2026-12-04T03:30:00")))
        self.assertTrue(manager.in_night_window(dt("2026-12-04T02:15:00")))

    def test_save_and_load_roundtrip(self):
        cfg = Config.from_dict()
        manager = VersionManager(VersionManager.bootstrap_state(), cfg)
        manager.propose("1.0.1", dt("2026-12-03T10:00:00"))
        manager.start_gray("1.0.1", "001", dt("2026-12-04T03:30:00"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "versions.json"
            manager.save(path)
            loaded = VersionManager.load(path, cfg)
        self.assertEqual(loaded.current, "1.0.0")
        self.assertEqual(loaded.gray_version().version, "1.0.1")

    def test_bootstrap_when_state_file_missing(self):
        cfg = Config.from_dict()
        with tempfile.TemporaryDirectory() as tmp:
            manager = VersionManager.load(Path(tmp) / "none.json", cfg)
        self.assertEqual(manager.current, "1.0.0")


if __name__ == "__main__":
    unittest.main()
