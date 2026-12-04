"""当天班表：按星期几决定是否开机、跑哪些 App、最多跑多少条任务。

班表只决定"什么时候可以跑、跑谁"，不授权具体任务；具体任务仍以白名单为准。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, time
from pathlib import Path
from typing import Any

from .config import ConfigError, parse_clock

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass(frozen=True)
class Shift:
    name: str
    start: time
    end: time
    apps: tuple[str, ...] = field(default_factory=tuple)
    max_tasks: int | None = None

    def contains(self, moment: datetime) -> bool:
        current = moment.time()
        if self.start <= self.end:
            return self.start <= current < self.end
        # 跨零点班次，例如 23:30–00:30
        return current >= self.start or current < self.end

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Shift":
        name = str(raw.get("name", "")).strip()
        if not name:
            raise ConfigError("班次缺少 name")
        try:
            start_h, start_m = parse_clock(str(raw["start"]))
            end_h, end_m = parse_clock(str(raw["end"]))
        except KeyError as exc:
            raise ConfigError(f"班次 {name} 缺少 {exc.args[0]}") from exc
        apps = raw.get("apps", [])
        max_tasks = raw.get("max_tasks")
        return cls(
            name=name,
            start=time(start_h, start_m),
            end=time(end_h, end_m),
            apps=tuple(str(a) for a in apps),
            max_tasks=int(max_tasks) if max_tasks is not None else None,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "start": self.start.strftime("%H:%M"),
            "end": self.end.strftime("%H:%M"),
            "apps": list(self.apps),
            "max_tasks": self.max_tasks,
        }


class Schedule:
    def __init__(self, shifts: dict[str, list[Shift]]):
        self._shifts = shifts

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Schedule":
        shifts_raw = raw.get("shifts", raw)
        if not isinstance(shifts_raw, dict):
            raise ConfigError("班表 shifts 必须是对象")
        shifts: dict[str, list[Shift]] = {}
        for day, items in shifts_raw.items():
            key = str(day).lower()
            if key not in WEEKDAYS:
                raise ConfigError(f"未知星期: {day}")
            if not isinstance(items, list):
                raise ConfigError(f"{day} 的班次必须是数组")
            shifts[key] = [Shift.from_dict(item) for item in items]
        return cls(shifts)

    @classmethod
    def load(cls, path: str | Path) -> "Schedule":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ConfigError(f"班表根节点必须是对象: {path}")
        return cls.from_dict(raw)

    def shift_at(self, moment: datetime) -> Shift | None:
        day_key = WEEKDAYS[moment.weekday()]
        for shift in self._shifts.get(day_key, []):
            if shift.contains(moment):
                return shift
        return None

    def for_day(self, day: str | int) -> list[Shift]:
        key = WEEKDAYS[int(day)] if isinstance(day, int) else str(day).lower()
        return list(self._shifts.get(key, []))

    def to_dict(self) -> dict[str, Any]:
        return {
            "shifts": {
                day: [shift.to_dict() for shift in shifts]
                for day, shifts in self._shifts.items()
            }
        }
