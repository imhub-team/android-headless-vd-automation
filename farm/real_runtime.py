"""真机执行脚本的拟人运行时。

这是 ``artifacts/day-run/day_cruise.py`` / ``artifacts/safe-run/*`` 这类真机
脚本唯一允许的触摸入口：

- 读取 ``config/farm.json`` 的 ``humanize.enabled``；为 false 时**直接拒绝启动**，
  不允许退回固定 ``sleep`` + 固定坐标的旧逻辑。
- 每次 ``tap`` / ``swipe`` / ``drag`` 都先向 :class:`HumanizeEngine` 要等待时间
  与触摸参数，再执行引擎给出的命令。
- 引擎状态持久化到 ``~/.farm-humanize.json``（可用环境变量覆盖），动作日志写
  ``~/shots/humanize-actions.jsonl``，与 shell 适配层使用同一套限速/风控数据。
- 风控命中、非作息、日上限、分段休息等阻塞动作：风控/作息/上限直接抛
  :class:`HumanizeHalt` 让调用方停机；分段休息则睡满后重试，不丢任务。
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .config import Config, ConfigError
from .humanize import (
    Action,
    ActionLogger,
    HumanizeConfig,
    HumanizeEngine,
    HumanizeError,
    RiskOutcome,
)

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


class HumanizeUnavailable(RuntimeError):
    """引擎被关闭或配置缺失；调用方必须停机。"""


class HumanizeHalt(RuntimeError):
    """引擎要求当天/当前时段停跑（风控、作息、日上限、周休）。"""


def parse_enabled(value: Any, *, source: str = "humanize.enabled") -> bool:
    """把配置/环境变量里的开关解析成 bool；非法值直接报错，不猜。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in _TRUE:
            return True
        if lowered in _FALSE:
            return False
    raise HumanizeError(f"{source} 必须是布尔值，收到 {value!r}")


def resolve_enabled(cfg: Config, override: bool | None = None) -> bool:
    """优先级：显式参数 > 环境变量 FARM_HUMANIZE_ENABLED > 配置文件。"""
    if override is not None:
        return bool(override)
    env = os.environ.get("FARM_HUMANIZE_ENABLED")
    if env is not None:
        return parse_enabled(env, source="FARM_HUMANIZE_ENABLED")
    return parse_enabled(cfg.get("humanize.enabled", True))


@dataclass
class ShellTouchDevice:
    """把引擎算好的触摸命令交给 adb/rish 执行。"""

    run: Callable[[str], Any]
    width: int = 720
    height: int = 1610
    display: int | None = None

    def screen_size(self) -> tuple[int, int]:
        return self.width, self.height

    def _prefix(self) -> str:
        return "input" if self.display is None else f"input -d {int(self.display)}"

    def swipe(self, x: int, y1: int, y2: int, duration_ms: int) -> None:
        self.run(
            f"{self._prefix()} swipe {int(x)} {int(y1)} {int(x)} "
            f"{int(y2)} {int(duration_ms)}"
        )

    def tap(self, x: int, y: int, hold_ms: int) -> None:
        # input tap 不支持按住时长；hold_ms 保留给支持 motionevent 的适配层。
        self.run(f"{self._prefix()} tap {int(x)} {int(y)}")


class HumanizeRuntime:
    """带持久化状态/总开关的真机触摸门面。"""

    def __init__(
        self,
        repo_root: str | Path | None = None,
        *,
        shell: Callable[[str], Any],
        screen_size: tuple[int, int] = (720, 1610),
        display: int | None = None,
        page: str = "",
        task_id: str = "",
        enabled: bool | None = None,
        state_path: str | Path | None = None,
        jsonl_path: str | Path | None = None,
        config_path: str | Path | None = None,
        clock: Callable[[], datetime] | None = None,
        sleeper: Callable[[float], None] | None = None,
    ):
        root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[1]
        cfg_path = Path(config_path) if config_path is not None else root / "config" / "farm.json"
        try:
            cfg = Config.load(cfg_path)
        except ConfigError as exc:
            raise HumanizeUnavailable(f"拟人引擎配置不可用 {cfg_path}: {exc}") from exc

        if not resolve_enabled(cfg, enabled):
            raise HumanizeUnavailable(
                "humanize.enabled=false / FARM_HUMANIZE_ENABLED=0："
                "真机脚本拒绝启动，禁止退回固定节奏触摸"
            )

        hcfg = HumanizeConfig.from_config(cfg)
        width, height = (int(screen_size[0]), int(screen_size[1]))
        if width <= 0 or height <= 0:
            raise HumanizeError(f"屏幕尺寸非法: {screen_size!r}")

        self.repo_root = root
        self.cfg = hcfg
        self.page = page
        self.task_id = task_id
        self.display = display
        self.clock = clock or datetime.now
        self.sleep = sleeper or time.sleep
        self.touch = ShellTouchDevice(shell, width=width, height=height, display=display)
        self.screen_width = width
        self.screen_height = height
        self.state_path = Path(
            state_path
            or os.environ.get("FARM_HUMANIZE_STATE")
            or (Path.home() / ".farm-humanize.json")
        )
        self.jsonl_path = Path(
            jsonl_path
            or os.environ.get("FARM_HUMANIZE_JSONL")
            or (Path.home() / "shots" / "humanize-actions.jsonl")
        )
        self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = HumanizeEngine.load_state(
            hcfg, self.state_path, logger=ActionLogger(self.jsonl_path)
        )
        self.last_action: Action | None = None
        self.last_risk: RiskOutcome | None = None

    # ------------------------------------------------------------------ 内部
    def _now(self) -> datetime:
        return self.clock()

    def _save(self) -> None:
        self.engine.save_state(self.state_path)

    def _blocked(self, action: Action) -> None:
        self._save()
        detail = action.reason or action.kind
        raise HumanizeHalt(f"{action.kind}: {detail}")

    def _run(self, builder: Callable[[datetime], Action]) -> Action:
        """执行一个动作；分段休息睡满后重试，其它阻塞动作直接停跑。"""
        for _ in range(4):
            action = builder(self._now())
            if action.kind in {"segment_rest", "long_pause"}:
                # 休息/走神不是触摸动作：睡满后重试原本要做的 tap/swipe，
                # 不能把业务那次点击吞掉。
                self._save()
                self.sleep(max(0.0, action.wait_s))
                continue
            if action.kind in {"risk_halt", "weekly_rest", "off_hours", "daily_cap"}:
                self._blocked(action)
            if action.kind not in {"tap", "swipe_up", "swipe_down", "watch"}:
                self._save()
                raise HumanizeError(f"引擎返回未知动作: {action.kind}")
            if action.wait_s > 0:
                self.sleep(action.wait_s)
            if action.touch:
                command = action.command()
                if not command:
                    self._save()
                    raise HumanizeError(f"引擎动作 {action.kind} 没有可执行命令")
                self.touch.run(command)
            self._save()
            self.last_action = action
            return action
        self._save()
        raise HumanizeHalt("segment_rest/long_pause: 连续 4 次休息仍未恢复，停跑")

    # ------------------------------------------------------------------ 对外
    def tap(
        self,
        x: int,
        y: int,
        *,
        page: str | None = None,
        task_id: str | None = None,
        coins_before: int | float | None = None,
        coins_after: int | float | None = None,
    ) -> Action:
        return self._run(
            lambda now: self.engine.next_tap(
                now,
                int(x),
                int(y),
                page=self.page if page is None else page,
                task_id=self.task_id if task_id is None else task_id,
                screen_width=self.screen_width,
                screen_height=self.screen_height,
                coins_before=coins_before,
                coins_after=coins_after,
            )
        )

    def swipe(
        self,
        *,
        page: str | None = None,
        task_id: str | None = None,
        coins_before: int | float | None = None,
        coins_after: int | float | None = None,
    ) -> Action:
        return self._run(
            lambda now: self.engine.next_swipe(
                now,
                page=self.page if page is None else page,
                task_id=self.task_id if task_id is None else task_id,
                screen_width=self.screen_width,
                screen_height=self.screen_height,
                coins_before=coins_before,
                coins_after=coins_after,
            )
        )

    def drag(
        self,
        y1: int,
        y2: int,
        *,
        page: str | None = None,
        task_id: str | None = None,
        coins_before: int | float | None = None,
        coins_after: int | float | None = None,
    ) -> Action:
        return self._run(
            lambda now: self.engine.next_drag(
                now,
                y1=int(y1),
                y2=int(y2),
                page=self.page if page is None else page,
                task_id=self.task_id if task_id is None else task_id,
                screen_width=self.screen_width,
                screen_height=self.screen_height,
                coins_before=coins_before,
                coins_after=coins_after,
            )
        )

    def watch(
        self,
        video_duration_s: float | None = None,
        *,
        page: str | None = None,
        task_id: str | None = None,
    ) -> Action:
        return self._run(
            lambda now: self.engine.next_watch(
                now,
                video_duration_s=video_duration_s,
                page=self.page if page is None else page,
                task_id=self.task_id if task_id is None else task_id,
            )
        )

    def note_risk(
        self,
        text: str,
        *,
        page: str | None = None,
        task_id: str | None = None,
        coins_before: int | float | None = None,
        coins_after: int | float | None = None,
    ) -> RiskOutcome:
        outcome = self.engine.note_risk(
            self._now(),
            text,
            page=self.page if page is None else page,
            task_id=self.task_id if task_id is None else task_id,
            coins_before=coins_before,
            coins_after=coins_after,
        )
        self._save()
        self.last_risk = outcome
        if outcome.halted:
            raise HumanizeHalt(f"risk_halt: {text[:80]!r}")
        return outcome

    def status(self) -> dict[str, Any]:
        return self.engine.status()
