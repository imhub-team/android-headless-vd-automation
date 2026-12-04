from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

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
from farm.whitelist import Whitelist

from .helpers import DOUYIN_WHITELIST, REPO_ROOT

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
        self.assertIn("候选不会自动接入白名单", text)

    def test_markdown_has_probe_machine_and_fixture_label(self):
        report = build_report_from_catalog(
            json.loads(CATALOG.read_text(encoding="utf-8")),
            "douyin",
            self.cfg,
        )
        text = report.to_markdown()
        self.assertIn("`000`", text)
        self.assertIn("offline_fixture", text)

    def test_auto_retire_is_applied_to_whitelist(self):
        whitelist = Whitelist.load(DOUYIN_WHITELIST)
        report = build_report_from_catalog(
            json.loads(CATALOG.read_text(encoding="utf-8")),
            "douyin",
            self.cfg,
            whitelist=whitelist,
        )
        self.assertEqual(
            [item["task_id"] for item in report.auto_retire_applied],
            ["dy_open_chest"],
        )
        decision = whitelist.authorize("dy_open_chest")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "retired")
        # 候选绝不自动接入：白名单条目数不变，且新任务仍不可授权。
        self.assertEqual(len(whitelist.tasks(include_inactive=True)), 6)
        self.assertFalse(whitelist.authorize("dy_sleep_checkin").allowed)
        self.assertIn("已自动摘除", report.to_markdown())

    def test_auto_retire_persists_to_whitelist_file(self):
        whitelist = Whitelist.load(DOUYIN_WHITELIST)
        report = build_report_from_catalog(
            json.loads(CATALOG.read_text(encoding="utf-8")),
            "douyin",
            self.cfg,
            whitelist=whitelist,
        )
        self.assertEqual(len(report.auto_retire_applied), 1)
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "tasks.douyin.json"
            whitelist.save(target)
            reloaded = Whitelist.load(target)
        self.assertEqual(reloaded.authorize("dy_open_chest").reason, "retired")
        self.assertIsNotNone(reloaded.get("dy_open_chest"))

    def test_gray_plan_is_one_machine_two_days(self):
        report = build_report_from_catalog(
            json.loads(CATALOG.read_text(encoding="utf-8")),
            "douyin",
            self.cfg,
        )
        plan = report.proposal["gray_plan"]
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0]["machines"], 1)
        self.assertEqual(plan[0]["days"], 2)
        self.assertEqual(plan[0]["target_machine"], "001")
        self.assertIn("灰度 2 天", report.to_markdown())

    def test_run_on_device_uses_same_classification(self):
        class FakeDevice:
            def __init__(self):
                self.opened: list[tuple[str, str]] = []

            def open_app(self, app, package):
                self.opened.append((app, package))

            def scan_entries(self, app, package):
                return [observation(task_name="新任务", is_new_task=True)]

        device = FakeDevice()
        report = ProbeRunner(self.cfg).run_on_device(
            device, "douyin", "抖音极速版", "com.example"
        )
        self.assertEqual(report.source, "device")
        self.assertEqual(report.entries[0]["action"], ACTION_CANDIDATE_GRAY)
        self.assertEqual(device.opened, [("douyin", "com.example")])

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
