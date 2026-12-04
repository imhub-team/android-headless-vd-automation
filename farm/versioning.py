"""任务脚本版本机制。

- 版本号必须是 ``major.minor.patch``。
- 候选版本只能在夜间窗口（默认 03:00–04:00，可配）灰度 / 转全量。
- 单版本灰度 1 台，至少观察 24h，最长 2 天；超时自动回滚。
- 转全量后 24h 监控：收益下跌 / 跳屏 / 卡顿 → 自动回滚上一版。
- 回滚是安全动作，任何时间都允许。
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .config import Config, ConfigError, parse_clock
from .events import (
    EventLog,
    VERSION_CANDIDATE,
    VERSION_GRAY,
    VERSION_PROMOTED,
    VERSION_ROLLBACK,
)

VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
FLEET_EVENT_MACHINE = "fleet"


class VersionError(ValueError):
    """版本操作非法（带稳定 reason 前缀，便于测试与日报）。"""


@dataclass(frozen=True, order=True)
class SemVer:
    major: int
    minor: int
    patch: int

    @classmethod
    def parse(cls, value: str) -> "SemVer":
        match = VERSION_RE.fullmatch(str(value).strip())
        if not match:
            raise VersionError(f"invalid_version: 版本号必须是 major.minor.patch: {value!r}")
        return cls(*(int(part) for part in match.groups()))

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"


@dataclass(frozen=True)
class VersionMetrics:
    revenue_drop_pct: float = 0.0
    screen_jumps: int = 0
    lag_ms: float = 0.0


@dataclass
class RollbackDecision:
    rolled_back: bool
    reasons: tuple[str, ...] = ()
    version: str = ""
    restored: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "rolled_back": self.rolled_back,
            "reasons": list(self.reasons),
            "version": self.version,
            "restored": self.restored,
        }


@dataclass
class VersionRecord:
    version: str
    status: str = "candidate"
    created_at: str = ""
    gray_started_at: str = ""
    promoted_at: str = ""
    rolled_back_at: str = ""
    gray_machines: list[str] = field(default_factory=list)
    previous: str = ""
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _parse_dt(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise VersionError(f"bad_timestamp: {value!r}") from exc


def _normalize(now: datetime) -> datetime:
    # 全项目使用本地朴素时间；带时区的输入先转本地再去掉 tzinfo。
    if now.tzinfo is not None:
        return now.astimezone().replace(tzinfo=None)
    return now


class VersionManager:
    def __init__(
        self,
        state: dict[str, Any],
        cfg: Config,
        *,
        events: EventLog | None = None,
    ):
        self.cfg = cfg
        self.events = events or EventLog()
        self.current = str(state.get("current", ""))
        self.previous = str(state.get("previous", ""))
        self._records: dict[str, VersionRecord] = {}
        for raw in state.get("versions", []):
            record = VersionRecord(**raw)
            SemVer.parse(record.version)
            self._records[record.version] = record
        if self.current and self.current not in self._records:
            raise VersionError(f"current 版本不在版本表中: {self.current}")

    # ---------- 载入 / 落盘 ----------

    @classmethod
    def bootstrap_state(cls) -> dict[str, Any]:
        return {
            "current": "1.0.0",
            "previous": "",
            "versions": [
                {
                    "version": "1.0.0",
                    "status": "full",
                    "created_at": "2026-11-25T03:30:00",
                    "promoted_at": "2026-11-25T03:30:00",
                    "note": "基线版本",
                }
            ],
        }

    @classmethod
    def load(
        cls,
        path: str | Path | None,
        cfg: Config,
        *,
        events: EventLog | None = None,
    ) -> "VersionManager":
        if path is None or not Path(path).exists():
            return cls(cls.bootstrap_state(), cfg, events=events)
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ConfigError(f"版本表根节点必须是对象: {path}")
        return cls(raw, cfg, events=events)

    def to_dict(self) -> dict[str, Any]:
        return {
            "current": self.current,
            "previous": self.previous,
            "versions": [record.to_dict() for record in self._records.values()],
        }

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return target

    # ---------- 查询 ----------

    def record(self, version: str) -> VersionRecord:
        try:
            return self._records[version]
        except KeyError as exc:
            raise VersionError(f"unknown_version: {version}") from exc

    def gray_version(self) -> VersionRecord | None:
        for record in self._records.values():
            if record.status == "gray":
                return record
        return None

    def status(self) -> dict[str, Any]:
        gray = self.gray_version()
        candidates = [r.version for r in self._records.values() if r.status == "candidate"]
        current = self._records.get(self.current)
        return {
            "current": self.current,
            "previous": self.previous,
            "current_status": current.status if current else "",
            "gray": gray.version if gray else "",
            "gray_machines": list(gray.gray_machines) if gray else [],
            "gray_started_at": gray.gray_started_at if gray else "",
            "candidates": candidates,
        }

    def in_night_window(self, now: datetime) -> bool:
        moment = _normalize(now).time()
        start_h, start_m = parse_clock(str(self.cfg.get("version.night_window_start", "03:00")))
        end_h, end_m = parse_clock(str(self.cfg.get("version.night_window_end", "04:00")))
        start = (start_h, start_m)
        end = (end_h, end_m)
        current = (moment.hour, moment.minute)
        if start <= end:
            return start <= current < end
        return current >= start or current < end

    # ---------- 状态迁移 ----------

    def propose(self, version: str, now: datetime) -> VersionRecord:
        parsed = SemVer.parse(version)
        moment = _normalize(now)
        if self.current and parsed <= SemVer.parse(self.current):
            raise VersionError(
                f"version_not_increasing: {version} 必须大于当前 {self.current}"
            )
        existing = self._records.get(version)
        if existing is not None:
            raise VersionError(f"version_exists: {version} 已存在（{existing.status}）")
        record = VersionRecord(
            version=str(parsed),
            status="candidate",
            created_at=moment.isoformat(timespec="seconds"),
            previous=self.current,
        )
        self._records[record.version] = record
        self.events.emit(
            moment,
            FLEET_EVENT_MACHINE,
            VERSION_CANDIDATE,
            version=record.version,
        )
        return record

    def start_gray(self, version: str, machine_id: str, now: datetime) -> VersionRecord:
        moment = _normalize(now)
        if not self.in_night_window(moment):
            raise VersionError("outside_night_window: 只允许夜间窗口升版")
        self._validate_production_machine(machine_id)
        record = self.record(version)
        if record.status != "candidate":
            raise VersionError(f"not_candidate: {version} 当前状态是 {record.status}")
        active_gray = self.gray_version()
        if active_gray is not None and active_gray.version != version:
            raise VersionError(f"gray_in_progress: 已有灰度版本 {active_gray.version}")
        record.status = "gray"
        record.gray_started_at = moment.isoformat(timespec="seconds")
        record.gray_machines = [machine_id]
        self.events.emit(
            moment,
            machine_id,
            VERSION_GRAY,
            version=version,
        )
        return record

    def promote(
        self,
        version: str,
        now: datetime,
        *,
        metrics: VersionMetrics | None = None,
    ) -> VersionRecord:
        moment = _normalize(now)
        if not self.in_night_window(moment):
            raise VersionError("outside_night_window: 只允许夜间窗口升版")
        record = self.record(version)
        if record.status != "gray":
            raise VersionError(f"not_gray: {version} 当前状态是 {record.status}")
        started = _parse_dt(record.gray_started_at)
        if started is None:
            raise VersionError(f"missing_gray_start: {version}")
        elapsed = moment - started
        min_hours = float(self.cfg.get("version.gray_min_hours", 24.0))
        max_hours = float(self.cfg.get("version.gray_max_hours", 48.0))
        if elapsed < timedelta(hours=min_hours):
            raise VersionError(
                f"gray_too_short: 已观察 {elapsed.total_seconds() / 3600:.1f}h，"
                f"至少 {min_hours}h"
            )
        if elapsed >= timedelta(hours=max_hours):
            raise VersionError(
                f"gray_expired: 已观察 {elapsed.total_seconds() / 3600:.1f}h，"
                f"超过 {max_hours}h"
            )
        if metrics is not None:
            reasons = self._metric_reasons(metrics)
            if reasons:
                raise VersionError(f"metrics_failed: {'; '.join(reasons)}")

        old_current = self.current
        if old_current and old_current in self._records:
            old_record = self._records[old_current]
            if old_record.status == "full":
                old_record.status = "superseded"
        record.status = "full"
        record.promoted_at = moment.isoformat(timespec="seconds")
        record.previous = old_current
        self.previous = old_current
        self.current = version
        self.events.emit(
            moment,
            FLEET_EVENT_MACHINE,
            VERSION_PROMOTED,
            version=version,
            previous=old_current,
        )
        return record

    def rollback(
        self,
        reason: str,
        now: datetime,
        *,
        version: str | None = None,
    ) -> RollbackDecision:
        """回滚到上一版；灰度回滚只取消灰度，不动当前生产版本。"""
        moment = _normalize(now)
        target = version or (self.gray_version().version if self.gray_version() else self.current)
        record = self.record(target)
        if record.status not in {"gray", "full"}:
            raise VersionError(f"not_rollbackable: {target} 当前状态是 {record.status}")

        if record.status == "gray":
            restored = self.current
            record.status = "rolled_back"
            record.rolled_back_at = moment.isoformat(timespec="seconds")
            record.note = reason
        else:
            restored = record.previous or self.previous
            if not restored:
                raise VersionError(f"no_previous_version: {target} 没有可回滚的上一版")
            record.status = "rolled_back"
            record.rolled_back_at = moment.isoformat(timespec="seconds")
            record.note = reason
            self.current = restored
            self.previous = ""
            restored_record = self._records.get(restored)
            if restored_record is not None and restored_record.status == "superseded":
                restored_record.status = "full"

        self.events.emit(
            moment,
            FLEET_EVENT_MACHINE,
            VERSION_ROLLBACK,
            version=target,
            reason=reason,
            restored=restored,
        )
        return RollbackDecision(True, (reason,), target, restored)

    # ---------- 监控 ----------

    def evaluate(self, metrics: VersionMetrics, now: datetime) -> RollbackDecision:
        """24h 监控窗口内评估；命中阈值立即自动回滚。"""
        moment = _normalize(now)
        gray = self.gray_version()
        if gray is not None:
            record = gray
            started = _parse_dt(record.gray_started_at)
        else:
            record = self._records.get(self.current)
            if record is None or record.status != "full":
                return RollbackDecision(False)
            started = _parse_dt(record.promoted_at)
        if started is None:
            return RollbackDecision(False)

        monitor_hours = float(self.cfg.get("version.monitor_hours", 24.0))
        if moment - started > timedelta(hours=monitor_hours):
            return RollbackDecision(False)

        reasons = self._metric_reasons(metrics)
        if not reasons:
            return RollbackDecision(False)
        decision = self.rollback("; ".join(reasons), moment, version=record.version)
        return decision

    def tick(self, now: datetime) -> RollbackDecision:
        """定时巡检：灰度超过最长观察期自动回滚。"""
        moment = _normalize(now)
        gray = self.gray_version()
        if gray is None:
            return RollbackDecision(False)
        started = _parse_dt(gray.gray_started_at)
        if started is None:
            return RollbackDecision(False)
        max_hours = float(self.cfg.get("version.gray_max_hours", 48.0))
        if moment - started >= timedelta(hours=max_hours):
            return self.rollback("gray_timeout", moment, version=gray.version)
        return RollbackDecision(False)

    # ---------- 内部 ----------

    def _metric_reasons(self, metrics: VersionMetrics) -> list[str]:
        reasons: list[str] = []
        max_drop = float(self.cfg.get("version.revenue_drop_pct", 20.0))
        max_jumps = int(self.cfg.get("version.max_screen_jumps", 0))
        max_lag = float(self.cfg.get("version.max_lag_ms", 800.0))
        if metrics.revenue_drop_pct > max_drop:
            reasons.append(f"revenue_drop:{metrics.revenue_drop_pct}>{max_drop}")
        if metrics.screen_jumps > max_jumps:
            reasons.append(f"screen_jump:{metrics.screen_jumps}>{max_jumps}")
        if metrics.lag_ms > max_lag:
            reasons.append(f"lag:{metrics.lag_ms}>{max_lag}")
        return reasons

    def _validate_production_machine(self, machine_id: str) -> None:
        from .executor import MachineIdError, validate_machine_id

        try:
            validate_machine_id(
                machine_id,
                int(self.cfg.get("farm.production_machines", 100)),
            )
        except MachineIdError as exc:
            raise VersionError(f"invalid_machine: {exc}") from exc
