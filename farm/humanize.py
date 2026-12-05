"""拟人化操作引擎：统一产出「下一步动作 + 等待多久」。

背景
----
PRD 第七节要求"像真人、不像机器"。历史实现把滑动/点击写成固定节奏
（``sleep(3)``、固定坐标连点），实测一天就把账号刷成「设备异常 + 广告单价
58→18」。本模块把所有触摸节奏、几何、停顿、限速、作息、风控降速集中到
一处，调用方只问"下一步做什么、等多久"，不再自己写常量。

设计边界
--------
- 纯本地、纯 Python 标准库，不引入任何付费依赖。
- 引擎只做决策，不直接碰 adb / 真机；真机触摸由 ``farm.humanize_device``
  或 shell 适配层执行。
- 所有随机都走可注入种子的 ``random.Random``，单测可完全复现。
- 时间由调用方传入（``now``），因此 dry-run 可以用虚拟时钟在毫秒级跑完 1 小时。
"""

from __future__ import annotations

import json
import math
import random
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .config import Config, parse_clock

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

TOUCH_KINDS = frozenset({"swipe_up", "swipe_down", "tap"})
BLOCKING_KINDS = frozenset(
    {"risk_halt", "weekly_rest", "off_hours", "daily_cap", "segment_rest"}
)
REAL_WAIT_KINDS = frozenset({"long_pause", "segment_rest", "watch"})

RISK_SIGNALS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("device_abnormal", ("设备异常", "设备环境异常", "device abnormal")),
    ("coins_exhausted", ("金币已领完", "金币领完", "已领完", "领完了")),
    ("captcha", ("验证码", "captcha")),
    ("face", ("人脸", "刷脸", "face verify")),
    ("slider", ("滑块", "slider")),
)

DEFAULT_RISK_JSONL = "artifacts/humanize/actions.jsonl"
DEFAULT_SUMMARY_JSON = "artifacts/humanize/daily-summary.json"


class HumanizeError(ValueError):
    """拟人引擎配置或状态非法。"""


def classify_risk(text: str) -> tuple[str, ...]:
    """从页面文案里识别风控信号（返回稳定顺序、去重后的 signal 列表）。"""
    if not text:
        return ()
    lowered = text.lower()
    hits: list[str] = []
    for signal, keywords in RISK_SIGNALS:
        for keyword in keywords:
            if keyword.lower() in lowered:
                hits.append(signal)
                break
    return tuple(hits)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _tupleize(value: Any) -> Any:
    """JSON 读回来的 list 递归转 tuple，供 ``random.Random.setstate`` 使用。"""
    if isinstance(value, list):
        return tuple(_tupleize(item) for item in value)
    return value


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HumanizeConfig:
    """拟人行为参数。默认值同时写在 ``config/farm.json`` 的 humanize 节。"""

    # 总开关：false 时真机脚本必须拒绝启动，禁止静默退回固定节奏。
    enabled: bool = True

    seed: int = 20261205

    # 滑动间隔：对数正态，禁止均匀分布
    swipe_interval_min_s: float = 5.0
    swipe_interval_max_s: float = 15.0
    swipe_interval_sigma: float = 0.25

    # 滑动距离：屏幕高度比例
    swipe_distance_min_ratio: float = 0.30
    swipe_distance_max_ratio: float = 0.80

    # 滑动速度与缓动
    swipe_speed_min_px_s: float = 300.0
    swipe_speed_max_px_s: float = 900.0
    swipe_ease_frames_min: int = 1
    swipe_ease_frames_max: int = 2
    frame_ms: int = 16

    # 单条停留：与视频时长自适应
    stay_min_s: float = 8.0
    stay_max_s: float = 30.0
    stay_video_ratio: float = 0.95
    stay_jitter: float = 0.15

    # 长停顿（走神）
    long_pause_every_min: int = 20
    long_pause_every_max: int = 40
    long_pause_min_s: float = 30.0
    long_pause_max_s: float = 120.0

    # 回看
    replay_probability: float = 0.05

    # 60 秒限速
    rate_limit_window_s: float = 60.0
    rate_limit_max_touches: int = 6

    # 作息
    active_start: str = "09:00"
    active_end: str = "23:00"

    # 单日时长与分段
    daily_cap_minutes: float = 240.0
    segment_minutes: float = 45.0
    segment_rest_min_s: float = 600.0
    segment_rest_max_s: float = 900.0

    # 每周休息
    weekly_rest_enabled: bool = True
    weekly_rest_count: int = 1

    # 风控自适应
    risk_task_streak: int = 2
    risk_halt_streak: int = 3
    risk_pace_factor: float = 4.0
    risk_daily_cap_factor: float = 0.5
    risk_task_cooldown_hours: float = 2.0

    # 触摸目标屏幕（真机适配层可覆盖）
    screen_width_px: int = 720
    screen_height_px: int = 1610

    # 点击按住时长
    tap_hold_min_ms: int = 40
    tap_hold_max_ms: int = 120

    # 产物
    jsonl_path: str = DEFAULT_RISK_JSONL
    summary_path: str = DEFAULT_SUMMARY_JSON

    def __post_init__(self) -> None:
        if self.swipe_interval_min_s <= 0 or self.swipe_interval_max_s <= self.swipe_interval_min_s:
            raise HumanizeError("swipe_interval_min_s/max_s 必须为正且 min < max")
        if self.swipe_interval_sigma <= 0:
            raise HumanizeError("swipe_interval_sigma 必须 > 0")
        if not 0 < self.swipe_distance_min_ratio < self.swipe_distance_max_ratio <= 1:
            raise HumanizeError("swipe_distance 比例必须满足 0 < min < max <= 1")
        if self.swipe_speed_min_px_s <= 0 or self.swipe_speed_max_px_s <= self.swipe_speed_min_px_s:
            raise HumanizeError("swipe_speed 必须为正且 min < max")
        if not 1 <= self.swipe_ease_frames_min <= self.swipe_ease_frames_max <= 2:
            raise HumanizeError("缓动帧数只允许 1~2 帧")
        if self.frame_ms <= 0:
            raise HumanizeError("frame_ms 必须 > 0")
        if self.stay_min_s <= 0 or self.stay_max_s <= self.stay_min_s:
            raise HumanizeError("stay_min_s/max_s 必须为正且 min < max")
        if not 0 <= self.stay_jitter < 1:
            raise HumanizeError("stay_jitter 必须在 [0, 1)")
        if self.long_pause_every_min < 1 or self.long_pause_every_max < self.long_pause_every_min:
            raise HumanizeError("long_pause_every 范围非法")
        if self.long_pause_min_s <= 0 or self.long_pause_max_s <= self.long_pause_min_s:
            raise HumanizeError("long_pause 时长范围非法")
        if not 0 <= self.replay_probability <= 1:
            raise HumanizeError("replay_probability 必须在 [0, 1]")
        if self.rate_limit_window_s <= 0 or self.rate_limit_max_touches < 1:
            raise HumanizeError("限速参数非法")
        if self.daily_cap_minutes <= 0:
            raise HumanizeError("daily_cap_minutes 必须 > 0")
        if self.segment_minutes <= 0 or self.segment_minutes > self.daily_cap_minutes:
            raise HumanizeError("segment_minutes 必须 > 0 且不超过日上限")
        if self.segment_rest_min_s <= 0 or self.segment_rest_max_s <= self.segment_rest_min_s:
            raise HumanizeError("segment_rest 时长范围非法")
        if not 0 <= self.weekly_rest_count <= 7:
            raise HumanizeError("weekly_rest_count 必须在 0~7")
        if self.risk_task_streak < 1 or self.risk_halt_streak < 1:
            raise HumanizeError("风控连续次数阈值必须 >= 1")
        if self.risk_pace_factor < 1:
            raise HumanizeError("risk_pace_factor 必须 >= 1")
        if not 0 < self.risk_daily_cap_factor <= 1:
            raise HumanizeError("risk_daily_cap_factor 必须在 (0, 1]")
        if self.risk_task_cooldown_hours <= 0:
            raise HumanizeError("risk_task_cooldown_hours 必须 > 0")
        if self.screen_width_px <= 0 or self.screen_height_px <= 0:
            raise HumanizeError("屏幕尺寸必须 > 0")
        if self.tap_hold_min_ms < 0 or self.tap_hold_max_ms < self.tap_hold_min_ms:
            raise HumanizeError("tap_hold 范围非法")
        parse_clock(self.active_start)
        parse_clock(self.active_end)

    @classmethod
    def from_config(cls, cfg: Config) -> "HumanizeConfig":
        """从 ``config/farm.json`` 的 humanize 节读取；缺省值由 Config 补齐。"""
        section = cfg.section("humanize")
        known = {field_name for field_name in cls.__dataclass_fields__}
        values = {key: value for key, value in section.items() if key in known}
        try:
            return cls(**values)
        except TypeError as exc:  # 未知字段在 Config 里本不该出现
            raise HumanizeError(f"humanize 配置字段非法: {exc}") from exc

    def snapshot(self) -> dict[str, Any]:
        """用于 dry-run 结果里证明"结果与配置一致"。"""
        return {
            "enabled": self.enabled,
            "seed": self.seed,
            "swipe_interval_s": [self.swipe_interval_min_s, self.swipe_interval_max_s],
            "swipe_interval_sigma": self.swipe_interval_sigma,
            "swipe_distance_ratio": [
                self.swipe_distance_min_ratio,
                self.swipe_distance_max_ratio,
            ],
            "swipe_speed_px_s": [self.swipe_speed_min_px_s, self.swipe_speed_max_px_s],
            "stay_s": [self.stay_min_s, self.stay_max_s],
            "long_pause_every": [self.long_pause_every_min, self.long_pause_every_max],
            "long_pause_s": [self.long_pause_min_s, self.long_pause_max_s],
            "replay_probability": self.replay_probability,
            "rate_limit": [self.rate_limit_window_s, self.rate_limit_max_touches],
            "active_hours": [self.active_start, self.active_end],
            "daily_cap_minutes": self.daily_cap_minutes,
            "segment_minutes": self.segment_minutes,
            "weekly_rest": [self.weekly_rest_enabled, self.weekly_rest_count],
            "risk": {
                "task_streak": self.risk_task_streak,
                "halt_streak": self.risk_halt_streak,
                "pace_factor": self.risk_pace_factor,
                "daily_cap_factor": self.risk_daily_cap_factor,
                "task_cooldown_hours": self.risk_task_cooldown_hours,
            },
        }


# ---------------------------------------------------------------------------
# 动作
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Action:
    """下一步动作 + 从这一刻到下一步的等待秒数。

    ``touch=True`` 表示这个动作本身会产生一次触摸事件（滑动/点击）。
    ``long_pause`` / ``segment_rest`` / ``watch`` 不产生触摸。
    """

    kind: str
    wait_s: float
    params: dict[str, Any] = field(default_factory=dict)
    touch: bool = False
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "wait_s": round(float(self.wait_s), 3),
            "params": dict(self.params),
            "touch": self.touch,
            "reason": self.reason,
        }

    def command(self, display: int | None = None) -> str:
        """转成 Android ``input`` 命令；只允许由引擎计算出的参数。"""
        prefix = f"input -d {int(display)}" if display is not None else "input"
        if self.kind in {"swipe_up", "swipe_down"}:
            p = self.params
            return (
                f"{prefix} swipe {p['x']} {p['y1']} {p['x']} {p['y2']} "
                f"{p['duration_ms']}"
            )
        if self.kind == "tap":
            p = self.params
            return f"{prefix} tap {p['x']} {p['y']}"
        return ""


@dataclass(frozen=True)
class RiskOutcome:
    matched: bool
    signals: tuple[str, ...]
    task_cooldown_until: datetime | None
    halted: bool
    global_streak: int
    pace_factor: float
    daily_cap_s: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "matched": self.matched,
            "signals": list(self.signals),
            "task_cooldown_until": (
                self.task_cooldown_until.isoformat(timespec="seconds")
                if self.task_cooldown_until
                else None
            ),
            "halted": self.halted,
            "global_streak": self.global_streak,
            "pace_factor": self.pace_factor,
            "daily_cap_s": self.daily_cap_s,
        }


# ---------------------------------------------------------------------------
# 可观测：每动作一行 JSONL + 日汇总
# ---------------------------------------------------------------------------


class ActionLogger:
    """每动作一行 JSONL；同时保留内存记录便于 dry-run 直接统计。"""

    REQUIRED_KEYS = (
        "ts",
        "action",
        "params",
        "page",
        "coins_before",
        "coins_after",
        "risk_flag",
    )

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else None
        self.records: list[dict[str, Any]] = []

    def log(
        self,
        ts: datetime,
        action: str,
        *,
        params: Mapping[str, Any] | None = None,
        page: str = "",
        coins_before: int | float | None = None,
        coins_after: int | float | None = None,
        risk_flag: bool = False,
        task_id: str = "",
    ) -> dict[str, Any]:
        record: dict[str, Any] = {
            "ts": ts.isoformat(timespec="milliseconds"),
            "action": action,
            "params": dict(params or {}),
            "page": page,
            "coins_before": coins_before,
            "coins_after": coins_after,
            "risk_flag": bool(risk_flag),
        }
        if task_id:
            record["task_id"] = task_id
        self.records.append(record)
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    def log_action(
        self,
        ts: datetime,
        action: Action,
        *,
        page: str = "",
        task_id: str = "",
        coins_before: int | float | None = None,
        coins_after: int | float | None = None,
        risk_flag: bool = False,
    ) -> dict[str, Any]:
        return self.log(
            ts,
            action.kind,
            params=action.params,
            page=page,
            coins_before=coins_before,
            coins_after=coins_after,
            risk_flag=risk_flag,
            task_id=task_id,
        )


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    target = Path(path)
    records: list[dict[str, Any]] = []
    if not target.exists():
        return records
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            records.append(json.loads(line))
    return records


def summarize_records(
    records: Sequence[Mapping[str, Any]],
    *,
    window_s: float | None = None,
    day: str | date | None = None,
) -> dict[str, Any]:
    """日汇总：动作数、每分钟次数、间隔中位数、停顿次数、命中风控次数。"""
    if day is not None:
        if isinstance(day, datetime):
            day_text = day.date().isoformat()
        elif isinstance(day, date):
            day_text = day.isoformat()
        else:
            day_text = str(day)
        records = [
            record
            for record in records
            if str(record.get("ts", "")).startswith(day_text)
        ]
    touches = [r for r in records if r.get("action") in TOUCH_KINDS]
    touch_times = sorted(
        datetime.fromisoformat(str(r["ts"])) for r in touches if r.get("ts")
    )
    intervals = [
        (later - earlier).total_seconds()
        for earlier, later in zip(touch_times, touch_times[1:])
    ]
    # 长停顿/分段休息不是"滑动间隔"，统计中位数时排除。
    normal_intervals = [value for value in intervals if value <= 60.0]
    max_per_minute = 0
    start = 0
    for index, moment in enumerate(touch_times):
        while start <= index and touch_times[start] <= moment - timedelta(seconds=60):
            start += 1
        max_per_minute = max(max_per_minute, index - start + 1)
    duration_s = (
        float(window_s)
        if window_s is not None
        else (
            (touch_times[-1] - touch_times[0]).total_seconds()
            if len(touch_times) >= 2
            else 0.0
        )
    )
    per_minute = (
        round(len(touches) / (duration_s / 60.0), 3) if duration_s > 0 else 0.0
    )
    return {
        "actions": len(records),
        "touches": len(touches),
        "swipe_up": sum(1 for r in records if r.get("action") == "swipe_up"),
        "swipe_down": sum(1 for r in records if r.get("action") == "swipe_down"),
        "taps": sum(1 for r in records if r.get("action") == "tap"),
        "watch": sum(1 for r in records if r.get("action") == "watch"),
        "per_minute": per_minute,
        "duration_s": round(duration_s, 3),
        "median_interval_s": (
            round(statistics.median(normal_intervals), 3)
            if normal_intervals
            else None
        ),
        "interval_min_s": round(min(normal_intervals), 3) if normal_intervals else None,
        "interval_max_s": round(max(normal_intervals), 3) if normal_intervals else None,
        "long_pause_count": sum(
            1 for r in records if r.get("action") == "long_pause"
        ),
        "segment_rest_count": sum(
            1 for r in records if r.get("action") == "segment_rest"
        ),
        "risk_hit_count": sum(
            1
            for r in records
            if r.get("risk_flag") or r.get("action") == "risk_hit"
        ),
        "risk_halt_count": sum(
            1 for r in records if r.get("action") == "RISK_HALT"
        ),
        "max_touches_per_60s": max_per_minute,
    }


def summarize_jsonl(
    path: str | Path,
    *,
    window_s: float | None = None,
    day: str | date | None = None,
) -> dict[str, Any]:
    return summarize_records(read_jsonl(path), window_s=window_s, day=day)


def summary_markdown(summary: Mapping[str, Any], *, title: str = "拟人引擎日汇总") -> str:
    lines = [
        f"# {title}",
        "",
        "| 指标 | 值 |",
        "|---|---|",
        f"| 动作数 | {summary.get('actions')} |",
        f"| 触摸数 | {summary.get('touches')} |",
        f"| 每分钟触摸 | {summary.get('per_minute')} |",
        f"| 间隔中位数 (s) | {summary.get('median_interval_s')} |",
        f"| 间隔范围 (s) | {summary.get('interval_min_s')} ~ {summary.get('interval_max_s')} |",
        f"| 60 秒窗口最大触摸 | {summary.get('max_touches_per_60s')} |",
        f"| 长停顿次数 | {summary.get('long_pause_count')} |",
        f"| 分段休息次数 | {summary.get('segment_rest_count')} |",
        f"| 命中风控次数 | {summary.get('risk_hit_count')} |",
        f"| RISK_HALT 次数 | {summary.get('risk_halt_count')} |",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 可持久化状态
# ---------------------------------------------------------------------------


@dataclass
class EngineState:
    day: str = ""
    touch_history: list[datetime] = field(default_factory=list)
    actions_since_pause: int = 0
    next_pause_at: int = 0
    pause_due: bool = False
    segment_active_s: float = 0.0
    daily_active_s: float = 0.0
    rest_until: datetime | None = None
    risk_active: bool = False
    risk_streak_global: int = 0
    task_streak: dict[str, int] = field(default_factory=dict)
    task_cooldown_until: dict[str, datetime] = field(default_factory=dict)
    halted_day: str = ""
    halt_reason: str = ""
    replay_pending: bool = False
    total_actions: int = 0
    total_touches: int = 0
    risk_hits: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "day": self.day,
            "touch_history": [
                item.isoformat(timespec="milliseconds") for item in self.touch_history
            ],
            "actions_since_pause": self.actions_since_pause,
            "next_pause_at": self.next_pause_at,
            "pause_due": self.pause_due,
            "segment_active_s": self.segment_active_s,
            "daily_active_s": self.daily_active_s,
            "rest_until": (
                self.rest_until.isoformat(timespec="seconds")
                if self.rest_until
                else None
            ),
            "risk_active": self.risk_active,
            "risk_streak_global": self.risk_streak_global,
            "task_streak": dict(self.task_streak),
            "task_cooldown_until": {
                key: value.isoformat(timespec="seconds")
                for key, value in self.task_cooldown_until.items()
            },
            "halted_day": self.halted_day,
            "halt_reason": self.halt_reason,
            "replay_pending": self.replay_pending,
            "total_actions": self.total_actions,
            "total_touches": self.total_touches,
            "risk_hits": self.risk_hits,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "EngineState":
        def _dt(value: Any) -> datetime | None:
            if not value:
                return None
            return datetime.fromisoformat(str(value))

        return cls(
            day=str(data.get("day", "")),
            touch_history=[
                parsed
                for parsed in (_dt(item) for item in data.get("touch_history", []))
                if parsed is not None
            ],
            actions_since_pause=int(data.get("actions_since_pause", 0)),
            next_pause_at=int(data.get("next_pause_at", 0)),
            pause_due=bool(data.get("pause_due", False)),
            segment_active_s=float(data.get("segment_active_s", 0.0)),
            daily_active_s=float(data.get("daily_active_s", 0.0)),
            rest_until=_dt(data.get("rest_until")),
            risk_active=bool(data.get("risk_active", False)),
            risk_streak_global=int(data.get("risk_streak_global", 0)),
            task_streak={
                str(key): int(value)
                for key, value in dict(data.get("task_streak", {})).items()
            },
            task_cooldown_until={
                str(key): parsed
                for key, parsed in (
                    (key, _dt(value))
                    for key, value in dict(data.get("task_cooldown_until", {})).items()
                )
                if parsed is not None
            },
            halted_day=str(data.get("halted_day", "")),
            halt_reason=str(data.get("halt_reason", "")),
            replay_pending=bool(data.get("replay_pending", False)),
            total_actions=int(data.get("total_actions", 0)),
            total_touches=int(data.get("total_touches", 0)),
            risk_hits=int(data.get("risk_hits", 0)),
        )


# ---------------------------------------------------------------------------
# 引擎
# ---------------------------------------------------------------------------


class HumanizeEngine:
    """拟人引擎：产出动作、维护限速/作息/分段/风控状态。"""

    def __init__(
        self,
        cfg: HumanizeConfig,
        *,
        seed: int | None = None,
        state: EngineState | None = None,
        logger: ActionLogger | None = None,
    ):
        self.cfg = cfg
        self.rng = random.Random(cfg.seed if seed is None else seed)
        self.state = state or EngineState()
        self.logger = logger or ActionLogger()
        if self.state.next_pause_at <= 0:
            self.state.next_pause_at = self._next_pause_threshold()
        if not self.state.day:
            self.state.day = ""  # 第一次 _roll_day 会初始化

    # ---------- 基础属性 ----------

    @property
    def pace_factor(self) -> float:
        return self.cfg.risk_pace_factor if self.state.risk_active else 1.0

    @property
    def effective_daily_cap_s(self) -> float:
        factor = self.cfg.risk_daily_cap_factor if self.state.risk_active else 1.0
        return self.cfg.daily_cap_minutes * 60.0 * factor

    @property
    def halted(self) -> bool:
        return bool(self.state.halted_day)

    def status(self) -> dict[str, Any]:
        return {
            "day": self.state.day,
            "halted": self.halted,
            "halted_day": self.state.halted_day,
            "halt_reason": self.state.halt_reason,
            "risk_active": self.state.risk_active,
            "pace_factor": self.pace_factor,
            "daily_active_s": round(self.state.daily_active_s, 3),
            "daily_cap_s": round(self.effective_daily_cap_s, 3),
            "segment_active_s": round(self.state.segment_active_s, 3),
            "risk_streak_global": self.state.risk_streak_global,
            "task_streak": dict(self.state.task_streak),
            "task_cooldown_until": {
                key: value.isoformat(timespec="seconds")
                for key, value in self.state.task_cooldown_until.items()
            },
            "total_actions": self.state.total_actions,
            "total_touches": self.state.total_touches,
            "risk_hits": self.state.risk_hits,
        }

    # ---------- 时间 / 作息 ----------

    def _roll_day(self, now: datetime) -> None:
        today = now.date().isoformat()
        if self.state.day == today:
            return
        self.state.day = today
        self.state.daily_active_s = 0.0
        self.state.segment_active_s = 0.0
        self.state.rest_until = None
        self.state.risk_active = False
        self.state.risk_streak_global = 0
        self.state.task_streak.clear()
        self.state.halted_day = ""
        self.state.halt_reason = ""
        self.state.touch_history = [
            item for item in self.state.touch_history if item.date() == now.date()
        ]
        self.state.task_cooldown_until = {
            key: value
            for key, value in self.state.task_cooldown_until.items()
            if value > now
        }

    def _active_minutes(self) -> tuple[int, int]:
        start_h, start_m = parse_clock(self.cfg.active_start)
        end_h, end_m = parse_clock(self.cfg.active_end)
        return start_h * 60 + start_m, end_h * 60 + end_m

    def _in_active_hours(self, now: datetime) -> bool:
        start, end = self._active_minutes()
        current = now.hour * 60 + now.minute + now.second / 60.0
        if start == end:
            return True
        if start < end:
            return start <= current < end
        return current >= start or current < end

    def is_weekly_rest_day(self, day: date) -> bool:
        if not self.cfg.weekly_rest_enabled or self.cfg.weekly_rest_count <= 0:
            return False
        iso = day.isocalendar()
        chooser = random.Random(f"{self.cfg.seed}:{iso.year}-{iso.week}")
        count = min(self.cfg.weekly_rest_count, 7)
        return day.weekday() in chooser.sample(range(7), count)

    def _next_active_start(self, now: datetime) -> datetime:
        start_h, start_m = parse_clock(self.cfg.active_start)
        start_time = dtime(start_h, start_m)
        for offset in range(0, 10):
            candidate_day = now.date() + timedelta(days=offset)
            if self.is_weekly_rest_day(candidate_day):
                continue
            candidate = datetime.combine(candidate_day, start_time)
            if candidate > now:
                return candidate
        return now + timedelta(days=1)

    def _blocking_action(self, now: datetime) -> Action | None:
        if self.state.halted_day == now.date().isoformat():
            return Action(
                "risk_halt",
                max(1.0, (self._next_active_start(now) - now).total_seconds()),
                params={
                    "halted_day": self.state.halted_day,
                    "reason": self.state.halt_reason,
                },
                reason="RISK_HALT",
            )
        if self.is_weekly_rest_day(now.date()):
            return Action(
                "weekly_rest",
                max(1.0, (self._next_active_start(now) - now).total_seconds()),
                reason="weekly_rest",
            )
        if not self._in_active_hours(now):
            return Action(
                "off_hours",
                max(1.0, (self._next_active_start(now) - now).total_seconds()),
                reason="off_hours",
            )
        if self.state.daily_active_s >= self.effective_daily_cap_s - 1e-9:
            return Action(
                "daily_cap",
                max(1.0, (self._next_active_start(now) - now).total_seconds()),
                params={"daily_active_s": round(self.state.daily_active_s, 3)},
                reason="daily_cap",
            )
        if self.state.rest_until is not None:
            rest_until = self.state.rest_until
            if now < rest_until:
                return Action(
                    "segment_rest",
                    max(0.001, (rest_until - now).total_seconds()),
                    params={"rest_until": rest_until.isoformat(timespec="seconds")},
                    reason="segment_rest",
                )
            self.state.rest_until = None
        segment_cap = self.cfg.segment_minutes * 60.0
        if self.state.segment_active_s >= segment_cap - 1e-9:
            rest_s = self.rng.uniform(
                self.cfg.segment_rest_min_s, self.cfg.segment_rest_max_s
            )
            self.state.rest_until = now + timedelta(seconds=rest_s)
            self.state.segment_active_s = 0.0
            return Action(
                "segment_rest",
                rest_s,
                params={"rest_s": round(rest_s, 3)},
                reason="segment_rest",
            )
        return None

    # ---------- 随机分布 ----------

    def sample_interval(self) -> float:
        """滑动间隔：对数正态（中位数 = sqrt(min*max)），再按风控倍率放大。"""
        low = self.cfg.swipe_interval_min_s
        high = self.cfg.swipe_interval_max_s
        mu = math.log(math.sqrt(low * high))
        value = self.rng.lognormvariate(mu, self.cfg.swipe_interval_sigma)
        value = _clamp(value, low, high)
        return value * self.pace_factor

    def sample_stay(self, video_duration_s: float | None = None) -> float:
        """单条停留：与视频时长自适应，落在 8~30 秒。"""
        low = self.cfg.stay_min_s
        high = self.cfg.stay_max_s
        if video_duration_s is not None and video_duration_s > 0:
            base = video_duration_s * self.cfg.stay_video_ratio
        else:
            base = self.rng.uniform(low, high)
        jitter = self.rng.uniform(1.0 - self.cfg.stay_jitter, 1.0 + self.cfg.stay_jitter)
        return _clamp(base * jitter, low, high)

    def _next_pause_threshold(self) -> int:
        return self.rng.randint(
            self.cfg.long_pause_every_min, self.cfg.long_pause_every_max
        )

    def _sample_long_pause(self) -> float:
        return self.rng.uniform(self.cfg.long_pause_min_s, self.cfg.long_pause_max_s)

    # ---------- 限速 ----------

    def _rate_limited_wait(self, now: datetime, sampled_s: float) -> float:
        """返回从 now 到下一次允许触摸的秒数。

        两道闸：
        1. 任意滑动窗口内触摸数 <= ``rate_limit_max_touches``；
        2. 最小间距 = window / max_touches（默认 10s），避免"5 秒连点 6 次
           然后歇 35 秒"的机器式爆发。
        """
        window = self.cfg.rate_limit_window_s
        maximum = self.cfg.rate_limit_max_touches
        min_gap = window / maximum
        candidate = now + timedelta(seconds=max(0.0, sampled_s))
        history = self.state.touch_history
        if history:
            last = history[-1]
            candidate = max(candidate, last + timedelta(seconds=min_gap))
        # 严格按"任意 60 秒内 <= 6"：加入 candidate 后，第 7 近的触摸
        # 必须已经落在 60 秒之外（含恰好 60 秒的边界）。
        for _ in range(1000):
            if len(history) < maximum:
                break
            boundary = history[-maximum]
            if (candidate - boundary).total_seconds() > window + 1e-9:
                break
            candidate = boundary + timedelta(seconds=window + 1e-6)
        return max(0.001, (candidate - now).total_seconds())

    def _record_touch(self, now: datetime) -> None:
        self.state.touch_history.append(now)
        cutoff = now - timedelta(days=1)
        self.state.touch_history = [
            item for item in self.state.touch_history if item > cutoff
        ]
        self.state.total_touches += 1

    # ---------- 动作构造 ----------

    def _make_swipe(
        self,
        direction: str,
        *,
        screen_height: int | None = None,
        screen_width: int | None = None,
        y1: int | None = None,
        y2: int | None = None,
    ) -> dict[str, Any]:
        height = max(2, int(screen_height or self.cfg.screen_height_px))
        width = max(2, int(screen_width or self.cfg.screen_width_px))
        if y1 is None or y2 is None:
            ratio = self.rng.uniform(
                self.cfg.swipe_distance_min_ratio, self.cfg.swipe_distance_max_ratio
            )
            distance = int(round(height * ratio))
            if direction == "up":
                y1 = int(round(height * self.rng.uniform(0.72, 0.88)))
                y2 = y1 - distance
            else:
                y1 = int(round(height * self.rng.uniform(0.12, 0.28)))
                y2 = y1 + distance
        y1 = max(1, min(height - 2, int(y1)))
        y2 = max(1, min(height - 2, int(y2)))
        distance = abs(y2 - y1)
        x = int(round(width * self.rng.uniform(0.35, 0.65)))
        x = max(1, min(width - 2, x))
        speed = self.rng.uniform(
            self.cfg.swipe_speed_min_px_s, self.cfg.swipe_speed_max_px_s
        )
        duration_ms = max(80, int(round(distance / speed * 1000.0)))
        return {
            "x": x,
            "y1": y1,
            "y2": y2,
            "distance_px": distance,
            "distance_ratio": round(distance / height, 4),
            "speed_px_s": round(speed, 2),
            "duration_ms": duration_ms,
            "ease_in_frames": self.rng.randint(
                self.cfg.swipe_ease_frames_min, self.cfg.swipe_ease_frames_max
            ),
            "ease_out_frames": self.rng.randint(
                self.cfg.swipe_ease_frames_min, self.cfg.swipe_ease_frames_max
            ),
            "frame_ms": self.cfg.frame_ms,
        }

    def _log_action(
        self,
        now: datetime,
        action: Action,
        *,
        page: str = "",
        task_id: str = "",
        coins_before: int | float | None = None,
        coins_after: int | float | None = None,
    ) -> None:
        self.logger.log_action(
            now,
            action,
            page=page,
            task_id=task_id,
            coins_before=coins_before,
            coins_after=coins_after,
        )

    # ---------- 对外动作 ----------

    def next_swipe(
        self,
        now: datetime,
        *,
        page: str = "",
        task_id: str = "",
        screen_height: int | None = None,
        screen_width: int | None = None,
        coins_before: int | float | None = None,
        coins_after: int | float | None = None,
    ) -> Action:
        """下一条 feed 滑动（或长停顿/分段休息/停跑）。"""
        self._roll_day(now)
        block = self._blocking_action(now)
        if block is not None:
            # 只有"新建分段休息"才记一次；shell 按上限续睡时不重复刷日志。
            if block.kind == "segment_rest" and "rest_s" in block.params:
                self._log_action(now, block, page=page, task_id=task_id)
            return block
        if self.state.pause_due:
            wait = self._sample_long_pause()
            self.state.pause_due = False
            self.state.actions_since_pause = 0
            self.state.next_pause_at = self._next_pause_threshold()
            action = Action(
                "long_pause",
                wait,
                params={"seconds": round(wait, 3)},
                reason="walkabout",
            )
            self._log_action(now, action, page=page, task_id=task_id)
            return action
        if self.state.replay_pending:
            self.state.replay_pending = False
            wait = self._rate_limited_wait(now, self.sample_interval())
            params = self._make_swipe(
                "down", screen_height=screen_height, screen_width=screen_width
            )
            action = Action("swipe_down", wait, params, touch=True, reason="replay")
            action_time = now + timedelta(seconds=wait)
            self._record_touch(action_time)
            self.state.total_actions += 1
            self.state.segment_active_s += wait
            self.state.daily_active_s += wait
            self._log_action(
                action_time,
                action,
                page=page,
                task_id=task_id,
                coins_before=coins_before,
                coins_after=coins_after,
            )
            return action

        wait = self._rate_limited_wait(now, self.sample_interval())
        params = self._make_swipe(
            "up", screen_height=screen_height, screen_width=screen_width
        )
        action = Action("swipe_up", wait, params, touch=True)
        action_time = now + timedelta(seconds=wait)
        self._record_touch(action_time)
        self.state.total_actions += 1
        self.state.actions_since_pause += 1
        self.state.segment_active_s += wait
        self.state.daily_active_s += wait
        if self.state.actions_since_pause >= self.state.next_pause_at:
            self.state.pause_due = True
        if self.rng.random() < self.cfg.replay_probability:
            self.state.replay_pending = True
        self._log_action(
            action_time,
            action,
            page=page,
            task_id=task_id,
            coins_before=coins_before,
            coins_after=coins_after,
        )
        return action

    def next_drag(
        self,
        now: datetime,
        *,
        y1: int,
        y2: int,
        page: str = "",
        task_id: str = "",
        screen_height: int | None = None,
        screen_width: int | None = None,
        coins_before: int | float | None = None,
        coins_after: int | float | None = None,
    ) -> Action:
        """业务指定起止 y 的拖动（如任务中心列表）。

        坐标来自页面 OCR/布局，节奏、x、速度、时长、缓动仍由引擎决定；
        这是 ``next_tap`` 的滑动版本，避免业务为特定距离另写固定节奏。
        """
        self._roll_day(now)
        block = self._blocking_action(now)
        if block is not None:
            return block
        if self.state.pause_due:
            wait = self._sample_long_pause()
            self.state.pause_due = False
            self.state.actions_since_pause = 0
            self.state.next_pause_at = self._next_pause_threshold()
            action = Action(
                "long_pause",
                wait,
                params={"seconds": round(wait, 3)},
                reason="walkabout",
            )
            self._log_action(now, action, page=page, task_id=task_id)
            return action
        direction = "up" if int(y2) < int(y1) else "down"
        wait = self._rate_limited_wait(now, self.sample_interval())
        params = self._make_swipe(
            direction,
            screen_height=screen_height,
            screen_width=screen_width,
            y1=y1,
            y2=y2,
        )
        action = Action(
            f"swipe_{direction}",
            wait,
            params,
            touch=True,
            reason="business_scroll",
        )
        action_time = now + timedelta(seconds=wait)
        self._record_touch(action_time)
        self.state.total_actions += 1
        self.state.actions_since_pause += 1
        self.state.segment_active_s += wait
        self.state.daily_active_s += wait
        if self.state.actions_since_pause >= self.state.next_pause_at:
            self.state.pause_due = True
        self._log_action(
            action_time,
            action,
            page=page,
            task_id=task_id,
            coins_before=coins_before,
            coins_after=coins_after,
        )
        return action

    def next_watch(
        self,
        now: datetime,
        *,
        video_duration_s: float | None = None,
        page: str = "",
        task_id: str = "",
    ) -> Action:
        """看视频的停留动作（不触摸）；之后调用方再调 ``next_swipe``。"""
        self._roll_day(now)
        block = self._blocking_action(now)
        if block is not None:
            return block
        stay = self.sample_stay(video_duration_s)
        self.state.segment_active_s += stay
        self.state.daily_active_s += stay
        action = Action(
            "watch",
            stay,
            params={
                "video_duration_s": video_duration_s,
                "stay_s": round(stay, 3),
            },
            reason="watch_video",
        )
        self._log_action(now, action, page=page, task_id=task_id)
        return action

    def next_tap(
        self,
        now: datetime,
        x: int,
        y: int,
        *,
        page: str = "",
        task_id: str = "",
        screen_height: int | None = None,
        screen_width: int | None = None,
        coins_before: int | float | None = None,
        coins_after: int | float | None = None,
    ) -> Action:
        """一次拟人点击：坐标由调用方给（来自本地 OCR/模板），节奏由引擎给。"""
        self._roll_day(now)
        block = self._blocking_action(now)
        if block is not None:
            return block
        if self.state.pause_due:
            wait = self._sample_long_pause()
            self.state.pause_due = False
            self.state.actions_since_pause = 0
            self.state.next_pause_at = self._next_pause_threshold()
            action = Action(
                "long_pause",
                wait,
                params={"seconds": round(wait, 3)},
                reason="walkabout",
            )
            self._log_action(now, action, page=page, task_id=task_id)
            return action
        height = max(2, int(screen_height or self.cfg.screen_height_px))
        width = max(2, int(screen_width or self.cfg.screen_width_px))
        px = max(1, min(width - 2, int(x)))
        py = max(1, min(height - 2, int(y)))
        wait = self._rate_limited_wait(now, self.sample_interval())
        hold = self.rng.randint(self.cfg.tap_hold_min_ms, self.cfg.tap_hold_max_ms)
        action = Action(
            "tap",
            wait,
            params={"x": px, "y": py, "hold_ms": hold},
            touch=True,
        )
        action_time = now + timedelta(seconds=wait)
        self._record_touch(action_time)
        self.state.total_actions += 1
        self.state.actions_since_pause += 1
        self.state.segment_active_s += wait
        self.state.daily_active_s += wait
        if self.state.actions_since_pause >= self.state.next_pause_at:
            self.state.pause_due = True
        self._log_action(
            action_time,
            action,
            page=page,
            task_id=task_id,
            coins_before=coins_before,
            coins_after=coins_after,
        )
        return action

    # ---------- 风控 ----------

    def task_available(self, task_id: str, now: datetime) -> bool:
        self._roll_day(now)
        if self.state.halted_day == now.date().isoformat():
            return False
        if self.is_weekly_rest_day(now.date()) or not self._in_active_hours(now):
            return False
        if self.state.daily_active_s >= self.effective_daily_cap_s - 1e-9:
            return False
        cooldown = self.state.task_cooldown_until.get(task_id)
        return not (cooldown is not None and now < cooldown)

    def order_tasks(self, tasks: Sequence[Any], now: datetime) -> list[Any]:
        """每轮随机打散；同时剔除熔断中的任务。"""
        available = [
            task
            for task in tasks
            if self.task_available(str(getattr(task, "id", "")), now)
        ]
        self.rng.shuffle(available)
        return available

    def note_success(self, task_id: str = "") -> None:
        """一次无风控的完成任务：清零连续计数，但当天降速不自动恢复。"""
        if task_id:
            self.state.task_streak[task_id] = 0
        self.state.risk_streak_global = 0

    def note_risk(
        self,
        now: datetime,
        text: str = "",
        *,
        task_id: str = "",
        page: str = "",
        signals: Iterable[str] | None = None,
        coins_before: int | float | None = None,
        coins_after: int | float | None = None,
    ) -> RiskOutcome:
        """读到一个风控信号：立即降速 1/4、日上限减半，并按连续次数熔断。"""
        self._roll_day(now)
        found: list[str] = list(dict.fromkeys(signals or ()))
        for signal in classify_risk(text):
            if signal not in found:
                found.append(signal)
        if not found:
            return RiskOutcome(
                False,
                (),
                None,
                False,
                self.state.risk_streak_global,
                self.pace_factor,
                self.effective_daily_cap_s,
            )
        self.state.risk_active = True
        self.state.risk_hits += 1
        self.state.risk_streak_global += 1
        if task_id:
            self.state.task_streak[task_id] = self.state.task_streak.get(task_id, 0) + 1
        cooldown_until: datetime | None = None
        if task_id and self.state.task_streak.get(task_id, 0) >= self.cfg.risk_task_streak:
            cooldown_until = now + timedelta(hours=self.cfg.risk_task_cooldown_hours)
            self.state.task_cooldown_until[task_id] = cooldown_until
        halted = self.state.risk_streak_global >= self.cfg.risk_halt_streak
        if halted:
            self.state.halted_day = now.date().isoformat()
            self.state.halt_reason = ",".join(found)
        self.logger.log(
            now,
            "risk_hit",
            params={
                "signals": found,
                "text": text[:200],
                "task_streak": self.state.task_streak.get(task_id, 0) if task_id else 0,
                "global_streak": self.state.risk_streak_global,
                "task_cooldown_until": (
                    cooldown_until.isoformat(timespec="seconds")
                    if cooldown_until
                    else None
                ),
            },
            page=page,
            coins_before=coins_before,
            coins_after=coins_after,
            risk_flag=True,
            task_id=task_id,
        )
        if halted:
            self.logger.log(
                now,
                "RISK_HALT",
                params={
                    "reason": self.state.halt_reason,
                    "signals": found,
                    "halted_day": self.state.halted_day,
                },
                page=page,
                coins_before=coins_before,
                coins_after=coins_after,
                risk_flag=True,
                task_id=task_id,
            )
        return RiskOutcome(
            True,
            tuple(found),
            cooldown_until,
            halted,
            self.state.risk_streak_global,
            self.pace_factor,
            self.effective_daily_cap_s,
        )

    def observe_screen(self, now: datetime, screen: Any, *, task_id: str = "") -> RiskOutcome:
        """对 ``ScreenState`` 做风控识别（鸭子类型，避免循环依赖）。"""
        kind = getattr(screen, "kind", "")
        kind_value = getattr(kind, "value", str(kind))
        signals: list[str] = []
        if kind_value == "captcha":
            signals.append("captcha")
        elif kind_value == "face":
            signals.append("face")
        text = getattr(screen, "text", "") or getattr(screen, "label", "")
        return self.note_risk(
            now, text, task_id=task_id, page=getattr(screen, "label", ""), signals=signals
        )

    # ---------- 日汇总 ----------

    def daily_summary(
        self, *, window_s: float | None = None, day: str | date | None = None
    ) -> dict[str, Any]:
        """当前进程内日志的日汇总；runner 可在收工/跨天时调用。"""
        return summarize_records(self.logger.records, window_s=window_s, day=day)

    def write_daily_summary(
        self,
        path: str | Path,
        *,
        window_s: float | None = None,
        day: str | date | None = None,
        title: str = "拟人引擎日汇总",
    ) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            summary_markdown(
                self.daily_summary(window_s=window_s, day=day), title=title
            ),
            encoding="utf-8",
        )
        return target

    # ---------- 持久化 ----------

    def save_state(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "state": self.state.to_dict(),
            "rng_state": self.rng.getstate(),
        }
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return target

    @classmethod
    def load_state(
        cls,
        cfg: HumanizeConfig,
        path: str | Path,
        *,
        logger: ActionLogger | None = None,
    ) -> "HumanizeEngine":
        target = Path(path)
        if not target.exists():
            return cls(cfg, logger=logger)
        payload = json.loads(target.read_text(encoding="utf-8"))
        state = EngineState.from_dict(payload.get("state", {}))
        engine = cls(cfg, state=state, logger=logger)
        rng_state = payload.get("rng_state")
        if rng_state:
            engine.rng.setstate(_tupleize(rng_state))
        return engine


# ---------------------------------------------------------------------------
# Dry-run
# ---------------------------------------------------------------------------


@dataclass
class DryRunResult:
    seconds: int
    seed: int
    start: str
    summary: dict[str, Any]
    invariants: dict[str, bool]
    config: dict[str, Any]
    records: list[dict[str, Any]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(self.invariants.values())

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "humanize_dry_run",
            "seconds": self.seconds,
            "seed": self.seed,
            "start": self.start,
            "summary": self.summary,
            "invariants": self.invariants,
            "ok": self.ok,
            "config": self.config,
            "records": self.records,
        }

    def to_markdown(self) -> str:
        lines = [
            f"# 拟人引擎 dry-run {self.seconds}s",
            "",
            f"- 起点：{self.start}",
            f"- 时长：{self.seconds}s",
            f"- seed：{self.seed}",
            "",
            summary_markdown(self.summary, title="dry-run 统计"),
            "## DoD 断言",
            "",
            "| 断言 | 结果 |",
            "|---|---|",
        ]
        for key, value in self.invariants.items():
            lines.append(f"| {key} | {'PASS' if value else 'FAIL'} |")
        lines.append("")
        return "\n".join(lines)


def _first_work_start(engine: HumanizeEngine, start: datetime) -> datetime:
    moment = start
    for _ in range(14):
        if not engine.is_weekly_rest_day(moment.date()):
            current = moment.time()
            if current < dtime(9, 0):
                return moment.replace(hour=9, minute=0, second=0, microsecond=0)
            if current < dtime(23, 0):
                return moment
        moment = (moment + timedelta(days=1)).replace(
            hour=9, minute=0, second=0, microsecond=0
        )
    return moment


def dry_run(
    seconds: int = 3600,
    cfg: HumanizeConfig | None = None,
    *,
    seed: int | None = None,
    start: datetime | None = None,
) -> DryRunResult:
    """用虚拟时钟模拟 N 秒；不 sleep、不碰真机。"""
    if seconds <= 0:
        raise HumanizeError("dry-run 时长必须 > 0")
    cfg = cfg or HumanizeConfig()
    engine = HumanizeEngine(cfg, seed=seed, logger=ActionLogger())
    actual_seed = cfg.seed if seed is None else seed
    moment = _first_work_start(engine, start or datetime(2026, 12, 7, 9, 5, 0))
    actual_start = moment
    end = moment + timedelta(seconds=seconds)
    steps = 0
    while moment < end and steps < 100000:
        action = engine.next_swipe(moment, page="dry_run")
        if action.kind in {"risk_halt", "weekly_rest", "off_hours", "daily_cap"}:
            break
        if action.kind == "segment_rest" and action.wait_s > (end - moment).total_seconds():
            break
        moment += timedelta(seconds=max(0.001, action.wait_s))
        steps += 1
    summary = summarize_records(engine.logger.records, window_s=seconds)
    median = summary["median_interval_s"]
    max_touches_possible = math.ceil(seconds / 60.0 * cfg.rate_limit_max_touches)
    invariants = {
        "touches_within_rate_cap": summary["touches"] <= max_touches_possible,
        "median_interval_in_config": (
            median is not None
            and cfg.swipe_interval_min_s - 1e-6
            <= float(median)
            <= cfg.swipe_interval_max_s + 1e-6
        ),
        "has_long_pause": summary["long_pause_count"] >= 1,
        "rate_limit_ok": summary["max_touches_per_60s"] <= cfg.rate_limit_max_touches,
        "interval_within_config": (
            summary["interval_min_s"] is not None
            and summary["interval_min_s"] >= cfg.swipe_interval_min_s - 1e-6
            and summary["interval_max_s"] is not None
            and summary["interval_max_s"] <= cfg.rate_limit_window_s + 1e-6
        ),
    }
    return DryRunResult(
        seconds=seconds,
        seed=actual_seed,
        start=actual_start.isoformat(timespec="seconds"),
        summary=summary,
        invariants=invariants,
        config=cfg.snapshot(),
        records=engine.logger.records,
    )
