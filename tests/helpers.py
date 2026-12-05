"""测试公共工具：假时钟、健康序列、执行器装配。"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from farm.config import Config
from farm.device import SimulatedDevice
from farm.events import EventLog
from farm.executor import Executor
from farm.schedule import Schedule
from farm.tiers import HealthSample
from farm.whitelist import Whitelist

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPO_ROOT / "config" / "farm.json"
SCHEDULE_PATH = REPO_ROOT / "config" / "schedule.json"
DOUYIN_WHITELIST = REPO_ROOT / "config" / "tasks.douyin.json"
KUAISHOU_WHITELIST = REPO_ROOT / "config" / "tasks.kuaishou.json"


class FakeClock:
    def __init__(self, moment: datetime):
        self.moment = moment
        self.slept: list[float] = []

    def now(self) -> datetime:
        return self.moment

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.moment += timedelta(seconds=seconds)


class HealthScript:
    """按脚本返回健康采样；耗尽后重复最后一个。"""

    def __init__(self, samples: list[HealthSample], default: HealthSample | None = None):
        if not samples and default is None:
            raise ValueError("至少需要一个采样")
        self._samples = list(samples)
        self._last = samples[-1] if samples else default
        self.calls = 0

    def __call__(self) -> HealthSample:
        self.calls += 1
        if self._samples:
            self._last = self._samples.pop(0)
        assert self._last is not None
        return self._last


def healthy() -> HealthSample:
    return HealthSample(30.0, 50.0, 10.0)


def make_executor(
    *,
    app: str = "douyin",
    screens=None,
    health: HealthScript | None = None,
    cfg_overrides=None,
    balances=None,
    now: datetime | None = None,
    humanizer=None,
):
    cfg = Config.load(CONFIG_PATH)
    if cfg_overrides:
        cfg = Config.from_dict(cfg_overrides)
    whitelist = Whitelist.load(DOUYIN_WHITELIST if app == "douyin" else KUAISHOU_WHITELIST)
    schedule = Schedule.load(SCHEDULE_PATH)
    device = SimulatedDevice(screens=screens or {})
    clock = FakeClock(now or datetime(2026, 12, 4, 10, 0, 0))
    events = EventLog()
    executor = Executor(
        whitelist,
        schedule,
        cfg,
        device,
        events=events,
        clock=clock,
        health_provider=health or HealthScript([healthy()]),
        balances=balances or {},
        humanizer=humanizer,
    )
    return executor, device, events, clock
