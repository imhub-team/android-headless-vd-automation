from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from farm.config import Config
from farm.report import ReportError, build_daily_report, load_payload, push_to_feishu

from .helpers import REPO_ROOT

INPUT = REPO_ROOT / "examples" / "daily_input.json"
WEBHOOK_ENV = "FARM_FEISHU_WEBHOOK"


class DailyReportTest(unittest.TestCase):
    def setUp(self):
        self.payload = load_payload(INPUT)
        self.text = build_daily_report(self.payload, Config.from_dict())

    def test_report_has_date_and_revenue(self):
        self.assertIn("# 真机农场日报（2026-12-04）", self.text)
        self.assertIn("¥12.34", self.text)
        self.assertIn("+4.6%", self.text)

    def test_report_has_probe_and_version_line(self):
        self.assertIn("- 探路与版本：", self.text)
        self.assertIn("探路 2 个 App", self.text)
        self.assertIn("候选 6 个", self.text)
        self.assertIn("自动摘除 2 个", self.text)
        self.assertIn("灰度中", self.text)
        self.assertIn("001", self.text)

    def test_report_has_alerts_and_event_counts(self):
        self.assertIn("007 抖音极速版", self.text)
        self.assertIn("need_human: 2", self.text)
        self.assertIn("rejected_not_in_whitelist: 1", self.text)

    def test_report_declares_fake_data_source(self):
        self.assertIn("示例假数据", self.text)

    def test_report_mentions_probe_machine_is_extra(self):
        self.assertIn("探路机 000", self.text)
        self.assertIn("不计入回本账", self.text)

    def test_missing_date_rejected(self):
        payload = dict(self.payload)
        payload.pop("date")
        with self.assertRaises(ReportError):
            build_daily_report(payload, Config.from_dict())

    def test_empty_sections_are_safe(self):
        text = build_daily_report({"date": "2026-12-04"}, Config.from_dict())
        self.assertIn("- 无", text)
        self.assertIn("## 探路与版本", text)


class FeishuPushTest(unittest.TestCase):
    def test_push_skipped_without_webhook(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(WEBHOOK_ENV, None)
            self.assertFalse(push_to_feishu("hello", Config.from_dict()))

    def test_push_rejects_non_feishu_webhook(self):
        with mock.patch.dict(
            os.environ, {WEBHOOK_ENV: "https://evil.example.com/hook"}, clear=False
        ):
            with self.assertRaises(ReportError):
                push_to_feishu("hello", Config.from_dict())


if __name__ == "__main__":
    unittest.main()
