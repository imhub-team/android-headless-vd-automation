from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from farm import cli
from farm.whitelist import Whitelist

from .helpers import DOUYIN_WHITELIST, REPO_ROOT

REPORT_INPUT = REPO_ROOT / "examples" / "daily_input.json"


def run_cli(args: list[str]) -> int:
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return cli.main(args)


class CliArtifactsTest(unittest.TestCase):
    def test_probe_cli_generates_md_and_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = run_cli(
                [
                    "probe",
                    "--app",
                    "douyin",
                    "--out-dir",
                    tmp,
                    "--now",
                    "2026-12-04T10:00:00",
                ]
            )
            self.assertEqual(code, 0)
            md_path = Path(tmp) / "probe-douyin.md"
            json_path = Path(tmp) / "probe-douyin.json"
            self.assertTrue(md_path.exists())
            self.assertTrue(json_path.exists())

            data = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(data["app"], "douyin")
            self.assertEqual(data["probe_machine"], "000")
            self.assertEqual(data["generated_at"], "2026-12-04T10:00:00")
            for entry in data["entries"]:
                for key in (
                    "task_name",
                    "entry_path",
                    "expected_coins",
                    "needs_ad",
                    "external_risk",
                    "conclusion",
                ):
                    self.assertIn(key, entry)

            text = md_path.read_text(encoding="utf-8")
            self.assertIn("任务名", text)
            self.assertIn("入口路径", text)
            self.assertIn("预期金币", text)
            self.assertIn("需否广告", text)
            self.assertIn("外跳风险", text)
            self.assertIn("结论", text)

    def test_probe_cli_auto_retires_into_whitelist(self):
        with tempfile.TemporaryDirectory() as tmp:
            whitelist_path = Path(tmp) / "tasks.douyin.json"
            whitelist_path.write_text(
                DOUYIN_WHITELIST.read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            code = run_cli(
                [
                    "probe",
                    "--app",
                    "douyin",
                    "--out-dir",
                    tmp,
                    "--whitelist",
                    str(whitelist_path),
                    "--apply-auto-retire",
                    "--now",
                    "2026-12-04T10:00:00",
                ]
            )
            self.assertEqual(code, 0)
            reloaded = Whitelist.load(whitelist_path)
            decision = reloaded.authorize("dy_open_chest")
            self.assertFalse(decision.allowed)
            self.assertEqual(decision.reason, "retired")
            data = json.loads(
                (Path(tmp) / "probe-douyin.json").read_text(encoding="utf-8")
            )
            self.assertEqual(
                [item["task_id"] for item in data["auto_retire_applied"]],
                ["dy_open_chest"],
            )

    def test_report_cli_generates_daily_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "daily.md"
            code = run_cli(
                [
                    "report",
                    "--input",
                    str(REPORT_INPUT),
                    "--out",
                    str(out),
                    "--now",
                    "2026-12-04T23:50:00",
                ]
            )
            self.assertEqual(code, 0)
            text = out.read_text(encoding="utf-8")
            self.assertIn("探路与版本", text)
            self.assertIn("2026-12-04", text)

    def test_tier_cli_prints_decision(self):
        with tempfile.TemporaryDirectory():
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = cli.main(["tier", "--temp", "44", "--mem", "50"])
            self.assertEqual(code, 0)
            data = json.loads(buffer.getvalue())
            self.assertEqual(data["tier"], "pause")

    def test_plan_cli_uses_simulated_device(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.main(["plan", "--machine", "001", "--now", "2026-12-04T10:00:00"])
        self.assertEqual(code, 0)
        data = json.loads(buffer.getvalue())
        self.assertEqual(data["machine_id"], "001")
        self.assertEqual(data["tier"], "full")
        self.assertEqual(len(data["executed"]), 6)

    def test_plan_cli_rejects_probe_machine(self):
        code = run_cli(["plan", "--machine", "000", "--now", "2026-12-04T10:00:00"])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
