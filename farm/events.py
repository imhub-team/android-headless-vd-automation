"""结构化事件日志。

所有拒绝、跳过、告警都会落一条事件，字段固定，便于日报统计和线上排查。
``need_human`` 事件必须带机器编号，方便直接定位到具体手机。
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

# 事件类型常量（字符串同时是落盘/报表里的事实标准）
REJECTED_NOT_IN_WHITELIST = "rejected_not_in_whitelist"
SKIPPED_UNKNOWN_UI = "skipped_unknown_ui"
SKIPPED_TIER_RESTRICTED = "skipped_tier_restricted"
SKIPPED_APP_PAUSED = "skipped_app_paused"
BLOCKED_EXTERNAL_INTENT = "blocked_external_intent"
NEED_HUMAN = "need_human"
TIER_PAUSE = "tier_pause"
TIER_RESUMED = "tier_resumed"
TIER_PAUSE_TIMEOUT = "tier_pause_timeout"
APP_PAUSED = "app_paused"
TASK_DONE = "task_done"
TASK_FAILED = "task_failed"
WITHDRAW_REMIND = "withdraw_remind"
WITHDRAW_DONE = "withdraw_done"
WITHDRAW_BLOCKED = "withdraw_blocked"
RISK_HIT = "risk_hit"
RISK_HALT = "risk_halt"
VERSION_GRAY = "version_gray"
VERSION_PROMOTED = "version_promoted"
VERSION_ROLLBACK = "version_rollback"
VERSION_CANDIDATE = "version_candidate"


@dataclass(frozen=True)
class Event:
    ts: datetime
    machine_id: str
    type: str
    app: str = ""
    task_id: str = ""
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts.isoformat(timespec="seconds"),
            "machine_id": self.machine_id,
            "type": self.type,
            "app": self.app,
            "task_id": self.task_id,
            "detail": dict(self.detail),
        }


class EventLog:
    """内存事件集合，可选追加写入 JSONL 文件。"""

    def __init__(self, path: str | Path | None = None):
        self._events: list[Event] = []
        self._path = Path(path) if path is not None else None

    def emit(
        self,
        ts: datetime,
        machine_id: str,
        event_type: str,
        *,
        app: str = "",
        task_id: str = "",
        **detail: Any,
    ) -> Event:
        if event_type == NEED_HUMAN and not machine_id:
            raise ValueError("need_human 事件必须带机器编号")
        event = Event(
            ts=ts,
            machine_id=machine_id,
            type=event_type,
            app=app,
            task_id=task_id,
            detail=detail,
        )
        self._events.append(event)
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")
        return event

    @property
    def events(self) -> tuple[Event, ...]:
        return tuple(self._events)

    def filter(
        self,
        *,
        event_type: str | None = None,
        machine_id: str | None = None,
        app: str | None = None,
    ) -> list[Event]:
        result = list(self._events)
        if event_type is not None:
            result = [e for e in result if e.type == event_type]
        if machine_id is not None:
            result = [e for e in result if e.machine_id == machine_id]
        if app is not None:
            result = [e for e in result if e.app == app]
        return result

    def count(self, event_type: str) -> int:
        return sum(1 for e in self._events if e.type == event_type)

    def counts(self) -> dict[str, int]:
        return dict(Counter(e.type for e in self._events))

    def needs_human(self) -> list[Event]:
        return self.filter(event_type=NEED_HUMAN)

    def to_list(self) -> list[dict[str, Any]]:
        return [e.to_dict() for e in self._events]

    def write_jsonl(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8") as fh:
            for event in self._events:
                fh.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")
        return target

    def extend(self, events: Iterable[Event]) -> None:
        self._events.extend(events)
