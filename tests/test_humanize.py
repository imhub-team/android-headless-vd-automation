from __future__ import annotations

import contextlib
import io
import json
import statistics
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from farm.cli import main as cli_main
from farm.config import Config
from farm.device import ScreenKind, ScreenState
from farm.humanize import (
    ActionLogger,
    HumanizeConfig,
    HumanizeEngine,
    HumanizeError,
    classify_risk,
    dry_run,
    read_jsonl,
    summarize_jsonl,
    summarize_records,
)
from farm.humanize_device import HumanizedTouch, ScriptedTouch
from farm.touch_policy import scan_fixed_touch

from .helpers import REPO_ROOT, FakeClock, make_executor


def make_config(**overrides) -> HumanizeConfig:
    """测试默认关掉周休/分段/长停顿，需要时再单独打开。"""
    base = {
        "seed": 7,
        "weekly_rest_enabled": False,
        "active_start": "00:00",
        "active_end": "23:59",
        "daily_cap_minutes": 100000.0,
        "segment_minutes": 100000.0,
        "long_pause_every_min": 100000,
        "long_pause_every_max": 100000,
        "rate_limit_max_touches": 1000,
    }
    base.update(overrides)
    return HumanizeConfig.from_config(Config.from_dict({"humanize": base}))


def max_touches_in_window(times: list[datetime], window_s: float = 60.0) -> int:
    best = 0
    start = 0
    for index, moment in enumerate(times):
        while start <= index and (moment - times[start]).total_seconds() > window_s:
            start += 1
        best = max(best, index - start + 1)
    return best


def run_swipes(engine: HumanizeEngine, count: int, start: datetime) -> list:
    actions = []
    moment = start
    for _ in range(count):
        action = engine.next_swipe(moment, page="test")
        actions.append(action)
        moment += timedelta(seconds=max(0.001, action.wait_s))
    return actions


class ConfigTest(unittest.TestCase):
    def test_repo_config_contains_defaults(self):
        cfg = HumanizeConfig.from_config(Config.load(REPO_ROOT / "config" / "farm.json"))
        self.assertTrue(cfg.enabled)
        self.assertEqual(cfg.swipe_interval_min_s, 5.0)
        self.assertEqual(cfg.swipe_interval_max_s, 15.0)
        self.assertEqual(cfg.rate_limit_max_touches, 6)
        self.assertEqual(cfg.daily_cap_minutes, 240.0)
        self.assertTrue(cfg.weekly_rest_enabled)

    def test_invalid_interval_rejected(self):
        with self.assertRaises(HumanizeError):
            make_config(swipe_interval_min_s=20, swipe_interval_max_s=10)

    def test_config_override_changes_distribution(self):
        cfg = make_config(
            swipe_interval_min_s=1.0,
            swipe_interval_max_s=2.0,
            rate_limit_max_touches=1000,
        )
        engine = HumanizeEngine(cfg)
        values = [engine.sample_interval() for _ in range(1000)]
        self.assertTrue(all(1.0 <= value <= 2.0 for value in values))
        self.assertTrue(1.0 <= statistics.median(values) <= 2.0)


class DistributionTest(unittest.TestCase):
    def test_interval_is_lognormal_not_uniform(self):
        engine = HumanizeEngine(make_config())
        values = [engine.sample_interval() for _ in range(4000)]
        self.assertTrue(all(5.0 <= value <= 15.0 for value in values))
        self.assertTrue(5.0 <= statistics.median(values) <= 15.0)
        # 10 个等宽桶：对数正态应明显尖峰，均匀分布不会。
        buckets = [0] * 10
        for value in values:
            index = min(9, int((value - 5.0) / 1.0))
            buckets[index] += 1
        mean = sum(buckets) / len(buckets)
        self.assertGreater(max(buckets) / mean, 1.5)
        self.assertGreater(buckets[4] + buckets[5], buckets[0] + buckets[9])
        self.assertGreater(len({round(value, 6) for value in values}), 100)

    def test_swipe_distance_speed_and_easing(self):
        engine = HumanizeEngine(make_config())
        actions = run_swipes(engine, 500, datetime(2026, 12, 7, 0, 0))
        for action in actions:
            params = action.params
            self.assertGreaterEqual(params["distance_ratio"], 0.30 - 0.002)
            self.assertLessEqual(params["distance_ratio"], 0.80 + 0.002)
            self.assertGreaterEqual(params["speed_px_s"], 300.0)
            self.assertLessEqual(params["speed_px_s"], 900.0)
            self.assertIn(params["ease_in_frames"], {1, 2})
            self.assertIn(params["ease_out_frames"], {1, 2})
            expected_ms = params["distance_px"] / params["speed_px_s"] * 1000.0
            self.assertLessEqual(abs(params["duration_ms"] - expected_ms), 2.0)

    def test_stay_adapts_to_video(self):
        engine = HumanizeEngine(make_config(stay_jitter=0.15))
        self.assertGreaterEqual(engine.sample_stay(5), 8.0)
        self.assertLessEqual(engine.sample_stay(5), 30.0)
        self.assertLessEqual(engine.sample_stay(60), 30.0)
        middle = [engine.sample_stay(20) for _ in range(200)]
        self.assertTrue(all(8.0 <= value <= 30.0 for value in middle))
        self.assertTrue(15.0 <= statistics.median(middle) <= 25.0)
        self.assertTrue(all(8.0 <= engine.sample_stay(None) <= 30.0 for _ in range(50)))

    def test_long_pause_inserted_every_20_to_40_items(self):
        engine = HumanizeEngine(
            make_config(
                long_pause_every_min=20,
                long_pause_every_max=40,
                rate_limit_max_touches=1000,
            )
        )
        actions = run_swipes(engine, 500, datetime(2026, 12, 7, 0, 0))
        gaps = []
        since_pause = 0
        pauses = 0
        for action in actions:
            if action.kind == "long_pause":
                pauses += 1
                gaps.append(since_pause)
                since_pause = 0
                self.assertTrue(30.0 <= action.wait_s <= 120.0)
            elif action.kind == "swipe_up":
                since_pause += 1
        self.assertGreaterEqual(pauses, 5)
        for gap in gaps[:-1]:
            self.assertGreaterEqual(gap, 20)
            self.assertLessEqual(gap, 40)

    def test_replay_probability(self):
        engine = HumanizeEngine(
            make_config(
                replay_probability=0.05,
                long_pause_every_min=100000,
                long_pause_every_max=100000,
                rate_limit_max_touches=1000,
                active_end="23:59",
            )
        )
        actions = run_swipes(engine, 4000, datetime(2026, 12, 7, 0, 0))
        ups = sum(1 for action in actions if action.kind == "swipe_up")
        downs = sum(1 for action in actions if action.kind == "swipe_down")
        self.assertGreater(ups, 3000)
        ratio = downs / ups
        self.assertGreaterEqual(ratio, 0.035)
        self.assertLessEqual(ratio, 0.065)
        previous = None
        for action in actions:
            if action.kind == "swipe_down":
                self.assertEqual(previous, "swipe_up")
            previous = action.kind

    def test_rate_limit_any_60_seconds(self):
        engine = HumanizeEngine(make_config(rate_limit_max_touches=6))
        actions = run_swipes(engine, 500, datetime(2026, 12, 7, 0, 0))
        times = []
        moment = datetime(2026, 12, 7, 0, 0)
        for action in actions:
            moment += timedelta(seconds=action.wait_s)
            if action.touch:
                times.append(moment)
        self.assertLessEqual(max_touches_in_window(times), 6)
        self.assertGreater(len(times), 100)

    def test_daily_cap_stops_touches(self):
        engine = HumanizeEngine(
            make_config(
                daily_cap_minutes=0.05,
                segment_minutes=0.05,
                segment_rest_min_s=0.001,
                segment_rest_max_s=0.002,
            )
        )
        now = datetime(2026, 12, 7, 0, 0)
        first = engine.next_swipe(now)
        self.assertTrue(first.touch)
        now += timedelta(seconds=first.wait_s)
        stop = engine.next_swipe(now)
        self.assertEqual(stop.kind, "daily_cap")
        self.assertFalse(stop.touch)
        self.assertFalse(engine.task_available("any", now))

    def test_segment_rest_after_45_minutes(self):
        engine = HumanizeEngine(
            make_config(
                daily_cap_minutes=1000.0,
                segment_minutes=0.05,
                segment_rest_min_s=1.0,
                segment_rest_max_s=2.0,
            )
        )
        now = datetime(2026, 12, 7, 0, 0)
        first = engine.next_swipe(now)
        now += timedelta(seconds=first.wait_s)
        rest = engine.next_swipe(now)
        self.assertEqual(rest.kind, "segment_rest")
        self.assertTrue(1.0 <= rest.wait_s <= 2.0)

    def test_active_hours(self):
        engine = HumanizeEngine(
            make_config(active_start="09:00", active_end="23:00")
        )
        early = engine.next_swipe(datetime(2026, 12, 7, 8, 59))
        self.assertEqual(early.kind, "off_hours")
        late = engine.next_swipe(datetime(2026, 12, 7, 23, 0))
        self.assertEqual(late.kind, "off_hours")
        inside = engine.next_swipe(datetime(2026, 12, 7, 9, 0))
        self.assertNotEqual(inside.kind, "off_hours")

    def test_weekly_rest_exactly_one_day(self):
        engine = HumanizeEngine(make_config(weekly_rest_enabled=True, weekly_rest_count=1))
        monday = date(2026, 12, 7)
        days = [engine.is_weekly_rest_day(monday + timedelta(days=offset)) for offset in range(7)]
        self.assertEqual(sum(days), 1)
        disabled = HumanizeEngine(make_config(weekly_rest_enabled=False))
        self.assertFalse(
            any(disabled.is_weekly_rest_day(monday + timedelta(days=offset)) for offset in range(7))
        )

    def test_task_order_is_shuffled(self):
        tasks = [SimpleNamespace(id=f"task_{index}") for index in range(5)]
        expected = {task.id for task in tasks}
        orders = set()
        for seed in range(50):
            engine = HumanizeEngine(make_config(seed=seed))
            ordered = engine.order_tasks(tasks, datetime(2026, 12, 7, 10, 0))
            self.assertEqual({task.id for task in ordered}, expected)
            orders.add(tuple(task.id for task in ordered))
        self.assertGreater(len(orders), 1)
        self.assertNotEqual(orders, {tuple(task.id for task in tasks)})


class ExecutorIntegrationTest(unittest.TestCase):
    def test_humanizer_shuffles_task_order(self):
        orders = set()
        for seed in range(6):
            humanizer = HumanizeEngine(make_config(seed=seed))
            executor, _, _, _ = make_executor(humanizer=humanizer)
            result = executor.run_shift("001")
            self.assertEqual(len(result.executed), 6)
            orders.add(tuple(result.executed))
        self.assertGreater(len(orders), 1)

    def test_three_risk_texts_halt_executor(self):
        humanizer = HumanizeEngine(make_config())
        screens = {
            "douyin": [
                ScreenState("douyin", ScreenKind.RECOGNIZED, label="任务中心", text="设备异常，领取失败")
                for _ in range(3)
            ]
        }
        executor, _, events, _ = make_executor(screens=screens, humanizer=humanizer)
        result = executor.run_shift("001")
        self.assertEqual(result.note, "risk_halt")
        self.assertTrue(humanizer.halted)
        self.assertEqual(len(result.executed), 0)
        self.assertEqual(events.count("risk_hit"), 3)
        self.assertEqual(events.count("risk_halt"), 1)


class RiskTest(unittest.TestCase):
    def test_classify_all_signals(self):
        self.assertEqual(classify_risk("设备异常，领取失败"), ("device_abnormal",))
        self.assertEqual(classify_risk("今日金币已领完"), ("coins_exhausted",))
        self.assertEqual(classify_risk("请输入验证码"), ("captcha",))
        self.assertEqual(classify_risk("请完成人脸核验"), ("face",))
        self.assertEqual(classify_risk("拖动滑块完成验证"), ("slider",))
        combined = classify_risk("设备异常 + 验证码")
        self.assertIn("device_abnormal", combined)
        self.assertIn("captcha", combined)

    def test_quarter_pace_and_half_daily_cap(self):
        engine = HumanizeEngine(make_config())
        self.assertEqual(engine.pace_factor, 1.0)
        self.assertEqual(engine.effective_daily_cap_s, 100000.0 * 60)
        engine.note_risk(datetime(2026, 12, 7, 10, 0), "设备异常", task_id="a")
        self.assertEqual(engine.pace_factor, 4.0)
        self.assertEqual(engine.effective_daily_cap_s, 100000.0 * 60 * 0.5)
        values = [engine.sample_interval() for _ in range(200)]
        self.assertTrue(all(20.0 <= value <= 60.0 for value in values))

    def test_two_hits_same_task_stops_task_two_hours(self):
        engine = HumanizeEngine(make_config())
        now = datetime(2026, 12, 7, 10, 0)
        engine.note_risk(now, "设备异常", task_id="a")
        outcome = engine.note_risk(now, "金币已领完", task_id="a")
        self.assertIsNotNone(outcome.task_cooldown_until)
        self.assertEqual(
            outcome.task_cooldown_until, now + timedelta(hours=2)
        )
        self.assertFalse(engine.task_available("a", now + timedelta(hours=1)))
        self.assertTrue(engine.task_available("b", now + timedelta(hours=1)))
        self.assertTrue(engine.task_available("a", now + timedelta(hours=2, seconds=1)))

    def test_three_consecutive_global_hits_halt_for_day(self):
        engine = HumanizeEngine(make_config())
        now = datetime(2026, 12, 7, 10, 0)
        engine.note_risk(now, "设备异常", task_id="a")
        engine.note_risk(now, "设备异常", task_id="a")
        outcome = engine.note_risk(now, "验证码", task_id="b")
        self.assertTrue(outcome.halted)
        self.assertTrue(engine.halted)
        halted = engine.next_swipe(now)
        self.assertEqual(halted.kind, "risk_halt")
        engine.note_success("b")
        self.assertTrue(engine.halted)
        next_day = datetime(2026, 12, 8, 10, 0)
        resumed = engine.next_swipe(next_day)
        self.assertNotEqual(resumed.kind, "risk_halt")
        self.assertFalse(engine.halted)
        self.assertEqual(engine.pace_factor, 1.0)

    def test_success_resets_consecutive_counter(self):
        engine = HumanizeEngine(make_config())
        now = datetime(2026, 12, 7, 10, 0)
        engine.note_risk(now, "设备异常", task_id="a")
        engine.note_success("a")
        outcome = engine.note_risk(now, "设备异常", task_id="a")
        self.assertIsNone(outcome.task_cooldown_until)
        self.assertEqual(outcome.global_streak, 1)
        self.assertFalse(outcome.halted)

    def test_risk_events_written_to_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "actions.jsonl"
            engine = HumanizeEngine(make_config(), logger=ActionLogger(path))
            now = datetime(2026, 12, 7, 10, 0)
            engine.note_risk(now, "设备异常", task_id="a")
            engine.note_risk(now, "设备异常", task_id="a")
            engine.note_risk(now, "验证码", task_id="b")
            records = read_jsonl(path)
        actions = [record["action"] for record in records]
        self.assertEqual(actions.count("risk_hit"), 3)
        self.assertEqual(actions.count("RISK_HALT"), 1)
        for record in records:
            for key in ActionLogger.REQUIRED_KEYS:
                self.assertIn(key, record)
            self.assertTrue(record["risk_flag"])


class LoggingTest(unittest.TestCase):
    def test_action_jsonl_has_required_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "actions.jsonl"
            engine = HumanizeEngine(make_config(), logger=ActionLogger(path))
            action = engine.next_swipe(
                datetime(2026, 12, 7, 10, 0),
                page="feed",
                coins_before=100,
                coins_after=130,
            )
            records = read_jsonl(path)
        self.assertEqual(len(records), 1)
        record = records[0]
        for key in ActionLogger.REQUIRED_KEYS:
            self.assertIn(key, record)
        self.assertEqual(record["action"], action.kind)
        self.assertEqual(record["page"], "feed")
        self.assertEqual(record["coins_before"], 100)
        self.assertEqual(record["coins_after"], 130)
        self.assertFalse(record["risk_flag"])
        self.assertIn("x", record["params"])

    def test_daily_summary_fields(self):
        records = [
            {
                "ts": "2026-12-07T10:00:00",
                "action": "swipe_up",
                "params": {},
                "page": "feed",
                "coins_before": 0,
                "coins_after": 0,
                "risk_flag": False,
            },
            {
                "ts": "2026-12-07T10:00:10",
                "action": "swipe_up",
                "params": {},
                "page": "feed",
                "coins_before": 0,
                "coins_after": 0,
                "risk_flag": False,
            },
            {
                "ts": "2026-12-07T10:00:30",
                "action": "long_pause",
                "params": {},
                "page": "feed",
                "coins_before": 0,
                "coins_after": 0,
                "risk_flag": False,
            },
            {
                "ts": "2026-12-07T10:00:40",
                "action": "risk_hit",
                "params": {},
                "page": "feed",
                "coins_before": 0,
                "coins_after": 0,
                "risk_flag": True,
            },
        ]
        summary = summarize_records(records, window_s=60)
        self.assertEqual(summary["actions"], 4)
        self.assertEqual(summary["touches"], 2)
        self.assertEqual(summary["long_pause_count"], 1)
        self.assertEqual(summary["risk_hit_count"], 1)
        self.assertEqual(summary["median_interval_s"], 10.0)
        self.assertEqual(summary["max_touches_per_60s"], 2)
        self.assertGreater(summary["per_minute"], 0)

    def test_daily_summary_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "actions.jsonl"
            summary_path = Path(tmp) / "summary.md"
            engine = HumanizeEngine(make_config(), logger=ActionLogger(path))
            engine.next_swipe(datetime(2026, 12, 7, 10, 0))
            engine.next_swipe(datetime(2026, 12, 7, 10, 0, 12))
            target = engine.write_daily_summary(summary_path, window_s=60)
            self.assertEqual(target, summary_path)
            text = summary_path.read_text(encoding="utf-8")
        self.assertIn("拟人引擎日汇总", text)
        self.assertIn("间隔中位数", text)

    def test_summary_filters_by_day(self):
        records = [
            {
                "ts": "2026-12-07T10:00:00.000",
                "action": "swipe_up",
                "params": {},
                "page": "",
                "coins_before": 0,
                "coins_after": 0,
                "risk_flag": False,
            },
            {
                "ts": "2026-12-08T10:00:00.000",
                "action": "swipe_up",
                "params": {},
                "page": "",
                "coins_before": 0,
                "coins_after": 0,
                "risk_flag": False,
            },
        ]
        self.assertEqual(summarize_records(records, day="2026-12-07")["actions"], 1)
        self.assertEqual(summarize_records(records, day="2026-12-08")["touches"], 1)

    def test_summary_jsonl_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "actions.jsonl"
            logger = ActionLogger(path)
            logger.log(datetime(2026, 12, 7, 10, 0, 0), "swipe_up")
            logger.log(datetime(2026, 12, 7, 10, 0, 12), "swipe_up")
            summary = summarize_jsonl(path, window_s=60)
        self.assertEqual(summary["touches"], 2)
        self.assertEqual(summary["median_interval_s"], 12.0)


class DryRunTest(unittest.TestCase):
    def test_one_hour_dod(self):
        cfg = HumanizeConfig.from_config(Config.load(REPO_ROOT / "config" / "farm.json"))
        result = dry_run(3600, cfg, seed=20261205)
        self.assertTrue(result.ok, result.invariants)
        self.assertLessEqual(result.summary["touches"], 360)
        self.assertIsNotNone(result.summary["median_interval_s"])
        self.assertGreaterEqual(result.summary["median_interval_s"], 5.0)
        self.assertLessEqual(result.summary["median_interval_s"], 15.0)
        self.assertGreaterEqual(result.summary["long_pause_count"], 1)
        self.assertLessEqual(result.summary["max_touches_per_60s"], 6)
        self.assertEqual(result.config["swipe_interval_s"], [5.0, 15.0])
        self.assertIn("touches_within_rate_cap", result.invariants)

    def test_dry_run_respects_custom_config(self):
        cfg = make_config(
            swipe_interval_min_s=20.0,
            swipe_interval_max_s=30.0,
            long_pause_every_min=5,
            long_pause_every_max=10,
            rate_limit_max_touches=1000,
            segment_minutes=1000.0,
        )
        result = dry_run(600, cfg, seed=3)
        summary = result.summary
        self.assertGreaterEqual(summary["median_interval_s"], 20.0)
        self.assertLessEqual(summary["median_interval_s"], 30.0)
        self.assertGreaterEqual(summary["long_pause_count"], 1)
        self.assertEqual(result.config["long_pause_every"], [5, 10])


class HumanizedTouchTest(unittest.TestCase):
    def test_swipe_tap_watch_all_go_through_engine(self):
        cfg = make_config()
        engine = HumanizeEngine(cfg)
        clock = FakeClock(datetime(2026, 12, 7, 10, 0, 0))
        touch = ScriptedTouch(width=720, height=1610)
        facade = HumanizedTouch(touch, engine, clock, page="feed")
        action = facade.swipe()
        self.assertEqual(len(touch.swipes), 1)
        self.assertAlmostEqual(clock.slept[-1], action.wait_s)
        tap_action = facade.tap(300, 800)
        self.assertEqual(len(touch.taps), 1)
        self.assertAlmostEqual(clock.slept[-1], tap_action.wait_s)
        watch_action = facade.watch(12)
        self.assertEqual(len(touch.taps), 1)
        self.assertTrue(8.0 <= watch_action.wait_s <= 30.0)

    def test_halt_does_not_sleep_or_touch(self):
        cfg = make_config()
        engine = HumanizeEngine(cfg)
        now = datetime(2026, 12, 7, 10, 0)
        for task in ("a", "b", "c"):
            engine.note_risk(now, "设备异常", task_id=task)
        clock = FakeClock(now)
        touch = ScriptedTouch()
        facade = HumanizedTouch(touch, engine, clock)
        action = facade.swipe()
        self.assertEqual(action.kind, "risk_halt")
        self.assertEqual(touch.swipes, [])
        self.assertEqual(clock.slept, [])


class CliTest(unittest.TestCase):
    def _run(self, argv: list[str]) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = cli_main(argv)
        return code, output.getvalue()

    def _cfg_file(self, tmp: str) -> str:
        path = Path(tmp) / "cli-config.json"
        path.write_text(
            json.dumps({"humanize": {"weekly_rest_enabled": False}}),
            encoding="utf-8",
        )
        return str(path)

    def test_next_shell_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, output = self._run(
                [
                    "--config",
                    self._cfg_file(tmp),
                    "humanize",
                    "--next",
                    "--state",
                    str(Path(tmp) / "state.json"),
                    "--jsonl",
                    str(Path(tmp) / "actions.jsonl"),
                    "--screen-height",
                    "1000",
                    "--display",
                    "7",
                    "--now",
                    "2026-12-07T10:00:00",
                    "--format",
                    "shell",
                ]
            )
            self.assertEqual(code, 0)
            self.assertIn("SWIPE input -d 7 swipe", output)
            self.assertIn("WAIT ", output)
            self.assertIn("REASON swipe_up", output)

    def test_state_persists_across_invocations(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            jsonl = Path(tmp) / "actions.jsonl"
            for index in range(7):
                moment = datetime(2026, 12, 7, 10, 0, 0) + timedelta(seconds=10 * index)
                code, _ = self._run(
                    [
                        "--config",
                        self._cfg_file(tmp),
                        "humanize",
                        "--next",
                        "--state",
                        str(state),
                        "--jsonl",
                        str(jsonl),
                        "--screen-height",
                        "1000",
                        "--now",
                        moment.isoformat(timespec="seconds"),
                        "--format",
                        "json",
                    ]
                )
                self.assertEqual(code, 0)
            records = read_jsonl(jsonl)
            self.assertEqual(len(records), 7)
            times = [datetime.fromisoformat(record["ts"]) for record in records]
            self.assertLessEqual(max_touches_in_window(times), 6)

    def test_risk_records_and_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            jsonl = Path(tmp) / "actions.jsonl"
            code, output = self._run(
                [
                    "humanize",
                    "--risk",
                    "设备异常，领取失败",
                    "--task-id",
                    "dy_open_chest",
                    "--state",
                    str(state),
                    "--jsonl",
                    str(jsonl),
                    "--now",
                    "2026-12-07T10:00:00",
                ]
            )
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(output)["matched"])
            records = read_jsonl(jsonl)
            self.assertEqual(records[0]["action"], "risk_hit")
            code, output = self._run(
                [
                    "humanize",
                    "--status",
                    "--state",
                    str(state),
                    "--jsonl",
                    str(jsonl),
                ]
            )
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(output)["risk_active"])

    def test_summary_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            jsonl = Path(tmp) / "actions.jsonl"
            out = Path(tmp) / "summary.md"
            logger = ActionLogger(jsonl)
            logger.log(datetime(2026, 12, 7, 10, 0, 0), "swipe_up")
            logger.log(datetime(2026, 12, 7, 10, 0, 10), "swipe_up")
            code, output = self._run(
                [
                    "humanize",
                    "--summary",
                    str(jsonl),
                    "--out",
                    str(out),
                ]
            )
            self.assertEqual(code, 0)
            summary_text = output.split("[humanize]")[0]
            self.assertEqual(json.loads(summary_text)["touches"], 2)
            self.assertIn("拟人引擎日汇总", out.read_text(encoding="utf-8"))


class TouchPolicyTest(unittest.TestCase):
    def test_repository_has_no_fixed_touch(self):
        self.assertEqual(scan_fixed_touch(REPO_ROOT), [])

    def test_scanner_flags_fixed_python_sleep(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "farm").mkdir()
            (root / "farm" / "bad.py").write_text(
                "import time\ntime.sleep(3)\n", encoding="utf-8"
            )
            violations = scan_fixed_touch(root)
        self.assertEqual(len(violations), 1)
        self.assertIn("fixed_sleep", violations[0])

    def test_scanner_flags_shell_touch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "scripts").mkdir()
            (root / "scripts" / "bad.sh").write_text(
                "input -d 1 swipe 300 1000 300 200 300\n", encoding="utf-8"
            )
            violations = scan_fixed_touch(root)
        self.assertTrue(any("shell_fixed_touch" in item for item in violations))


if __name__ == "__main__":
    unittest.main()
