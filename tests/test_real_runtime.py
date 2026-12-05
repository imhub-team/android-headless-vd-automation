from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from farm.cli import main as cli_main
from farm.config import Config
from farm.humanize import HumanizeConfig, HumanizeError
from farm.real_runtime import (
    HumanizeHalt,
    HumanizeRuntime,
    HumanizeUnavailable,
    parse_enabled,
    resolve_enabled,
)


class EnabledSwitchTest(unittest.TestCase):
    def test_default_enabled_true(self):
        cfg = HumanizeConfig.from_config(Config.from_dict({}))
        self.assertTrue(cfg.enabled)

    def test_config_false_is_honoured(self):
        cfg = Config.from_dict({"humanize": {"enabled": False}})
        self.assertFalse(resolve_enabled(cfg))
        self.assertFalse(HumanizeConfig.from_config(cfg).enabled)

    def test_explicit_override_wins_over_env(self):
        cfg = Config.from_dict({"humanize": {"enabled": False}})
        old = os.environ.get("FARM_HUMANIZE_ENABLED")
        os.environ["FARM_HUMANIZE_ENABLED"] = "1"
        try:
            self.assertTrue(resolve_enabled(cfg, None))
            self.assertFalse(resolve_enabled(cfg, False))
        finally:
            if old is None:
                os.environ.pop("FARM_HUMANIZE_ENABLED", None)
            else:
                os.environ["FARM_HUMANIZE_ENABLED"] = old

    def test_parse_enabled_rejects_garbage(self):
        self.assertTrue(parse_enabled("true"))
        self.assertFalse(parse_enabled("0"))
        with self.assertRaises(HumanizeError):
            parse_enabled("maybe")


def _write_config(tmp: Path, **humanize: object) -> Path:
    data = Config.from_dict({"humanize": humanize}).to_dict()
    path = tmp / "farm.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _runtime(
    tmp: Path,
    commands: list[str],
    sleeps: list[float],
    *,
    clock: list[datetime] | None = None,
    **humanize: object,
):
    base = {
        "weekly_rest_enabled": False,
        "active_start": "00:00",
        "active_end": "23:59",
        "daily_cap_minutes": 100000.0,
        "segment_minutes": 100000.0,
        "long_pause_every_min": 100000,
        "long_pause_every_max": 100000,
        "rate_limit_max_touches": 1000,
    }
    base.update(humanize)
    cfg_path = _write_config(tmp, **base)
    moment = clock if clock is not None else [datetime(2026, 12, 7, 10, 0, 0)]

    def sleeper(seconds: float) -> None:
        sleeps.append(seconds)
        moment[0] += __import__("datetime").timedelta(seconds=seconds)

    runtime = HumanizeRuntime(
        tmp,
        shell=commands.append,
        screen_size=(720, 1610),
        config_path=cfg_path,
        state_path=tmp / "state.json",
        jsonl_path=tmp / "actions.jsonl",
        clock=lambda: moment[0],
        sleeper=sleeper,
    )
    return runtime


class RuntimeTest(unittest.TestCase):
    def test_disabled_refuses_to_start(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            cfg_path = _write_config(tmp, enabled=False)
            with self.assertRaises(HumanizeUnavailable):
                HumanizeRuntime(
                    tmp,
                    shell=lambda cmd: None,
                    config_path=cfg_path,
                    state_path=tmp / "state.json",
                    jsonl_path=tmp / "a.jsonl",
                )

    def test_tap_goes_through_engine_and_persists(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            commands: list[str] = []
            sleeps: list[float] = []
            runtime = _runtime(tmp, commands, sleeps)
            action = runtime.tap(617, 1187)
            self.assertEqual(action.kind, "tap")
            self.assertEqual(len(commands), 1)
            self.assertTrue(commands[0].startswith("input tap "))
            self.assertGreater(action.wait_s, 0)
            self.assertEqual(len(sleeps), 1)
            state = json.loads((tmp / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["state"]["total_touches"], 1)
            records = (tmp / "actions.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(records), 1)

    def test_drag_uses_business_endpoints_but_engine_pacing(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            commands: list[str] = []
            sleeps: list[float] = []
            runtime = _runtime(tmp, commands, sleeps)
            action = runtime.drag(1100, 650)
            self.assertEqual(action.kind, "swipe_up")
            self.assertEqual(action.params["y1"], 1100)
            self.assertEqual(action.params["y2"], 650)
            self.assertGreaterEqual(action.params["speed_px_s"], 300.0)
            self.assertLessEqual(action.params["speed_px_s"], 900.0)
            self.assertIn("swipe", commands[0])

    def test_long_pause_applies_to_taps(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            commands: list[str] = []
            sleeps: list[float] = []
            runtime = _runtime(
                tmp,
                commands,
                sleeps,
                long_pause_every_min=1,
                long_pause_every_max=1,
                long_pause_min_s=1.0,
                long_pause_max_s=2.0,
            )
            runtime.tap(100, 100)
            action = runtime.tap(100, 100)
            self.assertEqual(action.kind, "long_pause")
            self.assertEqual(len(commands), 1)
            runtime.tap(100, 100)
            self.assertEqual(len(commands), 2)

    def test_segment_rest_sleeps_then_resumes(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            commands: list[str] = []
            sleeps: list[float] = []
            runtime = _runtime(
                tmp,
                commands,
                sleeps,
                daily_cap_minutes=100000.0,
                segment_minutes=0.05,
                segment_rest_min_s=1.0,
                segment_rest_max_s=2.0,
                clock=[datetime(2026, 12, 7, 10, 0, 0)],
            )
            runtime.tap(100, 100)
            runtime.tap(100, 100)
            self.assertEqual(len(commands), 2)
            self.assertTrue(any(value >= 1.0 for value in sleeps))

    def test_daily_cap_halts(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            commands: list[str] = []
            sleeps: list[float] = []
            runtime = _runtime(
                tmp,
                commands,
                sleeps,
                daily_cap_minutes=0.01,
                segment_minutes=0.01,
            )
            runtime.tap(100, 100)
            with self.assertRaises(HumanizeHalt):
                runtime.tap(100, 100)
            self.assertEqual(len(commands), 1)


class CliSwitchTest(unittest.TestCase):
    def test_no_humanize_next_fails_without_writing_touch(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            cfg_path = _write_config(tmp)
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli_main(
                    [
                        "--config",
                        str(cfg_path),
                        "humanize",
                        "--next",
                        "--no-humanize",
                        "--state",
                        str(tmp / "state.json"),
                        "--jsonl",
                        str(tmp / "actions.jsonl"),
                    ]
                )
            self.assertEqual(code, 2)
            self.assertIn("disabled", err.getvalue())
            self.assertFalse((tmp / "state.json").exists())

    def test_dry_run_still_works_when_disabled(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            cfg_path = _write_config(tmp, enabled=False)
            with contextlib.redirect_stdout(io.StringIO()):
                code = cli_main(
                    [
                        "--config",
                        str(cfg_path),
                        "humanize",
                        "--dry-run",
                        "3600",
                        "--out-dir",
                        str(tmp / "out"),
                    ]
                )
            self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
