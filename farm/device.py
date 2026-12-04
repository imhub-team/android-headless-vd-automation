"""设备适配层。

执行引擎只依赖这里的协议，不直接碰 adb / rish，因此单测可以完全不接真机。
真机接入属于第 1 关：把 ``TaskDevice`` 实现成"虚拟屏 + 抓帧 + 本地 OCR + input"
即可，引擎逻辑不用改。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Protocol

from .whitelist import TaskEntry


class ScreenKind(str, Enum):
    RECOGNIZED = "recognized"
    UNKNOWN = "unknown"
    CAPTCHA = "captcha"
    FACE = "face"
    LOGIN_LOST = "login_lost"
    EXTERNAL_INTENT = "external_intent"


@dataclass(frozen=True)
class ScreenState:
    """一帧画面的识别结果（由本地抓帧 + 本地 OCR/模板判定）。"""

    app: str
    kind: ScreenKind
    label: str = ""
    text: str = ""
    external_intent: str = ""

    @property
    def needs_human(self) -> bool:
        return self.kind in {ScreenKind.CAPTCHA, ScreenKind.FACE, ScreenKind.LOGIN_LOST}

    @property
    def wants_external(self) -> bool:
        return self.kind is ScreenKind.EXTERNAL_INTENT or bool(self.external_intent)


@dataclass
class StepResult:
    ok: bool
    coins: int = 0
    outcome: str = ""
    message: str = ""


@dataclass
class SimulatedDevice:
    """离线模拟设备：按脚本返回画面，绝不做任何真实点击。"""

    screens: dict[str, list[ScreenState]] = field(default_factory=dict)
    withdraw_outcomes: list[str] = field(default_factory=list)
    performed: list[str] = field(default_factory=list)
    opened: list[str] = field(default_factory=list)
    closed: list[str] = field(default_factory=list)
    suspend_count: int = 0
    resume_count: int = 0
    external_launches: list[str] = field(default_factory=list)

    def open_app(self, app: str) -> None:
        self.opened.append(app)

    def inspect(self, app: str) -> ScreenState:
        queue = self.screens.get(app)
        if queue:
            return queue.pop(0)
        return ScreenState(app=app, kind=ScreenKind.RECOGNIZED, label="task_home")

    def perform(self, app: str, task: TaskEntry) -> StepResult:
        self.performed.append(task.id)
        if task.kind == "withdraw":
            outcome = self.withdraw_outcomes.pop(0) if self.withdraw_outcomes else "success"
            return StepResult(ok=outcome == "success", coins=0, outcome=outcome)
        return StepResult(ok=True, coins=task.expected_coins)

    def close_app(self, app: str) -> None:
        self.closed.append(app)

    def suspend_secondary(self) -> None:
        self.suspend_count += 1

    def resume_secondary(self) -> None:
        self.resume_count += 1

    def open_external(self, target: str) -> None:
        """故意保留的方法：用于断言执行引擎永远不会调用它。"""
        self.external_launches.append(target)


class TaskDevice(Protocol):
    def open_app(self, app: str) -> None: ...

    def inspect(self, app: str) -> ScreenState: ...

    def perform(self, app: str, task: TaskEntry) -> StepResult: ...

    def close_app(self, app: str) -> None: ...

    def suspend_secondary(self) -> None: ...

    def resume_secondary(self) -> None: ...


class Clock(Protocol):
    def now(self) -> datetime: ...

    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)
