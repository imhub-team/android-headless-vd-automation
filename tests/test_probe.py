from __future__ import annotations

import json
import unittest
from datetime import datetime

from farm.config import Config
from farm.probe import (
    ACTION_AUTO_RETIRE,
    ACTION_CANDIDATE_GRAY,
    ACTION_CANDIDATE_NEW_APP,
    ACTION_CANDIDATE_RISK,
    ACTION_KEEP,
    ProbeObservation,
    ProbeRunner,
    build_report_from_catalog,
)

from .helpers import REPO_ROOT

CATALOG = REPO_ROOT / "config" / "probe_catalog.json"


def observation(**overrides):
    base = dict(
        task_name="任务",
        entry_path=("首页", "赚钱", "任务"),
        expected_coins=100,
        needs_ad=False,
        external_risk=False,
        kind="sign_in",
        days_zero_revenue=0,
        is_new_task=False,
        is_new_app=False,
        risk_notes="",
    )
    base.update(overrides)
    return ProbeObservation(**base)


class ProbeClassifyTest(unittest.TestCase):
    def setUp(self):
        self.runner = ProbeRunner(Config.from_dict())

    def test_healthy_old_task_kept(self):
        self.assertEqual(self.runner.classify(observation()).action, ACTION_KEEP)

    def test_old_task_zero_revenue_auto_retires(self):
        verdict = self.runner.classify(observation(days_zero_revenue=3))
        self.assertEqual(verdict.action, ACTION_AUTO_RETIRE)
        self.assertIn("连续 3 天 0 收益", verdict.reasons[0])

    def test_zero_revenue_threshold_is_configurable(self):
        runner = ProbeRunner(Config.from_dict({"probe": {"zero_revenue_days": 5}}))
        self.assertEqual(
            runner.classify(observation(days_zero_revenue=3)).action,
            ACTION_KEEP,
        )
        self.assertEqual(
            runner.classify(observation(days_zero_revenue=5)).action,
            ACTION_AUTO_RETIRE,
        )

    def test_new_light_task_goes_gray(self):
        verdict = self.runner.classify(observation(is_new_task=True, kind="watch_video"))
        self.assertEqual(verdict.action, ACTION_CANDIDATE_GRAY)
        self.assertIn("灰度", verdict.reasons[0])

    def test_ad_risk_goes_candidate_risk(self):
        verdict = self.runner.classify(
            observation(needs_ad=True, external_risk=True, kind="rewarded_ad")
        )
        self.assertEqual(verdict.action, ACTION_CANDIDATE_RISK)
        self.assertTrue(any("广告" in reason for reason in verdict.reasons))
        self.assertTrue(any("外部" in reason for reason in verdict.reasons))

    def test_risk_wins_over_new_light_task(self):
        verdict = self.runner.classify(
            observation(is_new_task=True, kind="sign_in", external_risk=True)
        )
        self.assertEqual(verdict.action, ACTION_CANDIDATE_RISK)

    def test_new_app_only_candidate_never_auto_join(self):
        verdict = self.runner.classify(
            observation(is_new_app=True, is_new_task=True, days_zero_revenue=30)
        )
        self.assertEqual(verdict.action, ACTION_CANDIDATE_NEW_APP)
        self.assertNotEqual(verdict.action, ACTION_CANDIDATE_GRAY)
        self.assertIn("绝不自动接入", verdict.reasons[-1])

    def test_unknown_kind_new_task_requires_human(self):
        verdict = self.runner.classify(observation(is_new_task=True, kind="mystery"))
        self.assertEqual(verdict.action, ACTION_CANDIDATE_RISK)


class ProbeReportTest(unittest.TestCase):
    def setUp(self):
        self.cfg = Config.from_dict()

    def test_fixture_report_contains_all_fields_and_conclusions(self):
        report = build_report_from_catalog(
            json.loads(CATALOG.read_text(encoding="utf-8")),
            "douyin",
            self.cfg,
            generated_at=datetime(2026, 12, 4, 10, 0, 0),
        )
        data = report.to_dict()
        self.assertEqual(data["probe_machine"], "000")
        self.assertEqual(len(data["entries"]), 6)
        actions = {entry["action"] for entry in data["entries"]}
        self.assertEqual(
            actions,
            {
                ACTION_KEEP,
                ACTION_AUTO_RETIRE,
                ACTION_CANDIDATE_GRAY,
                ACTION_CANDIDATE_NEW_APP,
                ACTION_CANDIDATE_RISK,
            },
        )
        for entry in data["entries"]:
            for key in (
                "task_name",
                "entry_path",
                "expected_coins",
                "needs_ad",
                "external_risk",
                "conclusion",
                "action",
            ):
                self.assertIn(key, entry)
        self.assertIn("老任务·开宝箱", data["proposal"]["auto_retire"])
        self.assertFalse(any("番茄短剧" == name for name in data["proposal"]["auto_retire"]))

    def test_markdown_table_has_required_columns(self):
        report = build_report_from_catalog(
            json.loads(CATALOG.read_text(encoding="utf-8")),
            "kuaishou",
            self.cfg,
        )
        text = report.to_markdown()
        self.assertIn("| 任务名 | 入口路径 | 预期金币 | 需否广告 | 外跳风险 | 结论 |", text)
        self.assertIn("快手极速版", text)
        self.assertIn("自动摘除", text)
        self.assertIn("不会自动修改白名单", text)

    def test_markdown_has_probe_machine_and_fixture_label(self):
        report = build_report_from_catalog(
            json.loads(CATALOG.read_text(encoding="utf-8")),
            "douyin",
            self.cfg,
        )
        text = report.to_markdown()
        self.assertIn("`000`", text)
        self.assertIn("offline_fixture", text)

    def test_run_on_device_uses_same_classification(self):
        class FakeDevice:
            def scan_entries(self, app, package):
                return [observation(task_name="新任务", is_new_task=True)]

        report = ProbeRunner(self.cfg).run_on_device(
            FakeDevice(), "douyin", "抖音极速版", "com.example"
        )
        self.assertEqual(report.source, "device")
        self.assertEqual(report.entries[0]["action"], ACTION_CANDIDATE_GRAY)

    def test_observation_accepts_string_path(self):
        obs = ProbeObservation.from_dict(
            {
                "task_name": "x",
                "entry_path": "首页 > 赚钱 > 签到",
                "expected_coins": 1,
                "needs_ad": False,
                "external_risk": False,
                "kind": "sign_in",
            }
        )
        self.assertEqual(obs.entry_path, ("首页", "赚钱", "签到"))


if __name__ == "__main__":
    unittest.main()
