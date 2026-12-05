"""把拟人引擎接到真实触摸层。

真机适配层只实现 ``TouchDevice``（swipe / tap / screen_size），所有节奏、
坐标、缓动、限速、风控降速都由 :class:`farm.humanize.HumanizeEngine` 决定。
禁止在业务代码里直接写 ``input swipe`` 或 ``sleep(3)``。
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from typing import Protocol

from .device import Clock, SystemClock
from .humanize import Action, HumanizeEngine


class TouchDevice(Protocol):
    """真机/模拟触摸层。坐标与时长必须由引擎传入。"""

    def screen_size(self) -> tuple[int, int]:
        """返回 (width, height)。"""

    def swipe(self, x: int, y1: int, y2: int, duration_ms: int) -> None: ...

    def tap(self, x: int, y: int, hold_ms: int) -> None: ...


@dataclass
class ScriptedTouch:
    """离线测试用：只记录，不碰真机。"""

    width: int = 720
    height: int = 1610
    swipes: list[tuple[int, int, int, int]] = field(default_factory=list)
    taps: list[tuple[int, int, int]] = field(default_factory=list)

    def screen_size(self) -> tuple[int, int]:
        return self.width, self.height

    def swipe(self, x: int, y1: int, y2: int, duration_ms: int) -> None:
        self.swipes.append((x, y1, y2, duration_ms))

    def tap(self, x: int, y: int, hold_ms: int) -> None:
        self.taps.append((x, y, hold_ms))


@dataclass
class AdbTouchDevice:
    """通过 adb / rish 执行触摸；只接受引擎算好的参数。"""

    display_id: int = 0
    serial: str = ""
    adb: str = "adb"
    width: int = 720
    height: int = 1610
    timeout_s: float = 30.0

    def screen_size(self) -> tuple[int, int]:
        return self.width, self.height

    def _run(self, args: list[str]) -> None:
        command = [self.adb]
        if self.serial:
            command.extend(["-s", self.serial])
        command.extend(["shell", *args])
        subprocess.run(
            command,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=self.timeout_s,
        )

    def swipe(self, x: int, y1: int, y2: int, duration_ms: int) -> None:
        self._run(
            [
                "input",
                "-d",
                str(self.display_id),
                "swipe",
                str(int(x)),
                str(int(y1)),
                str(int(x)),
                str(int(y2)),
                str(int(duration_ms)),
            ]
        )

    def tap(self, x: int, y: int, hold_ms: int) -> None:
        # input tap 不支持按住时长；hold_ms 保留给支持 motionevent 的适配层。
        self._run(
            [
                "input",
                "-d",
                str(self.display_id),
                "tap",
                str(int(x)),
                str(int(y)),
            ]
        )


class HumanizedTouch:
    """业务层唯一允许调用的触摸门面。

    ``wait_s`` 的语义是"从这一刻到动作执行"的等待（引擎在返回前已把
    限速/分段/长停顿算进去）。因此这里先 sleep、再执行触摸。
    """

    def __init__(
        self,
        touch: TouchDevice,
        engine: HumanizeEngine,
        clock: Clock | None = None,
        *,
        page: str = "",
        task_id: str = "",
        coins_before: int | float | None = None,
        coins_after: int | float | None = None,
    ):
        self.touch = touch
        self.engine = engine
        self.clock = clock or SystemClock()
        self.page = page
        self.task_id = task_id
        self.coins_before = coins_before
        self.coins_after = coins_after

    def _size(self) -> tuple[int, int]:
        width, height = self.touch.screen_size()
        return int(width), int(height)

    def _perform(self, action: Action) -> Action:
        if action.kind in {"risk_halt", "weekly_rest", "off_hours", "daily_cap"}:
            # 这些是"停跑"信号，不能真的 sleep 到明天；交给上层决定。
            return action
        if action.wait_s > 0:
            self.clock.sleep(action.wait_s)
        if action.kind in {"swipe_up", "swipe_down"}:
            self.touch.swipe(
                int(action.params["x"]),
                int(action.params["y1"]),
                int(action.params["y2"]),
                int(action.params["duration_ms"]),
            )
        elif action.kind == "tap":
            self.touch.tap(
                int(action.params["x"]),
                int(action.params["y"]),
                int(action.params["hold_ms"]),
            )
        return action

    def swipe(self) -> Action:
        width, height = self._size()
        action = self.engine.next_swipe(
            self.clock.now(),
            page=self.page,
            task_id=self.task_id,
            screen_width=width,
            screen_height=height,
            coins_before=self.coins_before,
            coins_after=self.coins_after,
        )
        return self._perform(action)

    def tap(self, x: int, y: int) -> Action:
        width, height = self._size()
        action = self.engine.next_tap(
            self.clock.now(),
            x,
            y,
            page=self.page,
            task_id=self.task_id,
            screen_width=width,
            screen_height=height,
            coins_before=self.coins_before,
            coins_after=self.coins_after,
        )
        return self._perform(action)

    def watch(self, video_duration_s: float | None = None) -> Action:
        action = self.engine.next_watch(
            self.clock.now(),
            video_duration_s=video_duration_s,
            page=self.page,
            task_id=self.task_id,
        )
        return self._perform(action)
