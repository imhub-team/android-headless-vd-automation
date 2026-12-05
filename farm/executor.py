"""执行者（副屏任务）引擎骨架。

一次班次固定流程：
1. 校验机器编号 → 2. 读当天班表 → 3. 读白名单 → 4. 每条任务执行前重新采样健康度
→ 5. 抓帧确认"画面认得" → 6. 命中未知画面/验证码/外跳就放弃并记录 → 7. 执行并记账。

引擎只依赖 ``TaskDevice`` 协议，真机适配层可以替换；单测用
``SimulatedDevice`` + 假时钟，永远不会碰真机或外网。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from .config import Config
from .device import Clock, ScreenKind, ScreenState, StepResult, SystemClock, TaskDevice
from .events import (
    APP_PAUSED,
    BLOCKED_EXTERNAL_INTENT,
    EventLog,
    NEED_HUMAN,
    REJECTED_NOT_IN_WHITELIST,
    RISK_HALT,
    RISK_HIT,
    SKIPPED_APP_PAUSED,
    SKIPPED_TIER_RESTRICTED,
    SKIPPED_UNKNOWN_UI,
    TASK_DONE,
    TASK_FAILED,
    TIER_PAUSE,
    TIER_PAUSE_TIMEOUT,
    TIER_RESUMED,
    WITHDRAW_BLOCKED,
    WITHDRAW_DONE,
    WITHDRAW_REMIND,
)
from .humanize import HumanizeEngine
from .schedule import Schedule, Shift
from .tiers import HealthSample, Tier, TierDecision, allowed_kinds, decide_tier
from .whitelist import TaskEntry, Whitelist, WhitelistDecision
from .withdraw import classify_result, plan_withdraw

MACHINE_ID_RE = re.compile(r"^\d{3}$")


class MachineIdError(ValueError):
    """机器编号非法。000 是探路机，不参与生产班次。"""


def validate_machine_id(machine_id: str, production_machines: int = 100) -> str:
    if not isinstance(machine_id, str) or not MACHINE_ID_RE.fullmatch(machine_id):
        raise MachineIdError(f"机器编号必须是 3 位数字: {machine_id!r}")
    number = int(machine_id)
    if number == 0:
        raise MachineIdError("000 是探路机，不参与生产班次")
    if number > production_machines:
        raise MachineIdError(f"机器编号超出生产机范围 001-{production_machines:03d}: {machine_id}")
    return machine_id


@dataclass
class RunResult:
    machine_id: str
    shift: str | None
    tier: str
    executed: list[str] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    paused_count: int = 0
    resumed: bool = False
    coins: int = 0
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "machine_id": self.machine_id,
            "shift": self.shift,
            "tier": self.tier,
            "executed": list(self.executed),
            "skipped": list(self.skipped),
            "paused_count": self.paused_count,
            "resumed": self.resumed,
            "coins": self.coins,
            "note": self.note,
        }


class Executor:
    def __init__(
        self,
        whitelist: Whitelist,
        schedule: Schedule,
        cfg: Config,
        device: TaskDevice,
        *,
        events: EventLog | None = None,
        clock: Clock | None = None,
        health_provider: Callable[[], HealthSample] | None = None,
        balances: dict[str, float] | None = None,
        humanizer: HumanizeEngine | None = None,
    ):
        self.whitelist = whitelist
        self.schedule = schedule
        self.cfg = cfg
        self.device = device
        self.events = events or EventLog()
        self.clock = clock or SystemClock()
        self.health_provider = health_provider or (lambda: HealthSample(30.0, 50.0, 10.0))
        self.balances = dict(balances or {})
        self.humanizer = humanizer
        self._paused_apps: set[str] = set()
        self._opened_apps: list[str] = []
        self._withdraw_day_total: dict[str, float] = {}

    # ---------- 对外入口 ----------

    def authorize_request(self, machine_id: str, app: str, task_id: str) -> WhitelistDecision:
        """白名单前置校验：清单外任务直接拒绝并留痕。"""
        self._validate_machine(machine_id)
        decision = self.whitelist.authorize(task_id)
        if not decision.allowed:
            self.events.emit(
                self.clock.now(),
                machine_id,
                REJECTED_NOT_IN_WHITELIST,
                app=app,
                task_id=task_id,
                reason=decision.reason,
            )
        return decision

    def run_shift(self, machine_id: str, now: datetime | None = None) -> RunResult:
        self._validate_machine(machine_id)
        moment = now or self.clock.now()
        shift = self.schedule.shift_at(moment)
        if shift is None:
            return RunResult(machine_id, None, "", note="outside_shift")

        initial = decide_tier(self.health_provider(), self.cfg)
        result = RunResult(machine_id, shift.name, initial.tier.value)
        if initial.tier is Tier.PAUSE:
            if not self._pause_and_wait(machine_id, initial):
                result.note = "pause_timeout"
                return result
            result.paused_count += 1
            result.resumed = True

        tasks = self._plan_tasks(shift)
        for task in tasks:
            if self.humanizer is not None and not self.humanizer.task_available(
                task.id, self.clock.now()
            ):
                result.skipped.append({"task_id": task.id, "reason": "risk_task_cooldown"})
                continue
            if task.app in self._paused_apps:
                result.skipped.append({"task_id": task.id, "reason": "app_paused"})
                self.events.emit(
                    self.clock.now(),
                    machine_id,
                    SKIPPED_APP_PAUSED,
                    app=task.app,
                    task_id=task.id,
                )
                continue

            health = decide_tier(self.health_provider(), self.cfg)
            if health.tier is Tier.PAUSE:
                if not self._pause_and_wait(machine_id, health):
                    result.note = "pause_timeout"
                    break
                result.paused_count += 1
                result.resumed = True
                health = decide_tier(self.health_provider(), self.cfg)

            if task.kind not in allowed_kinds(health.tier):
                result.skipped.append(
                    {"task_id": task.id, "reason": "tier_restricted", "tier": health.tier.value}
                )
                self.events.emit(
                    self.clock.now(),
                    machine_id,
                    SKIPPED_TIER_RESTRICTED,
                    app=task.app,
                    task_id=task.id,
                    tier=health.tier.value,
                    kind=task.kind,
                )
                continue

            # 防御性二次校验：即使任务来自计划，也必须仍在白名单内。
            auth = self.whitelist.authorize(task.id)
            if not auth.allowed:
                self.events.emit(
                    self.clock.now(),
                    machine_id,
                    REJECTED_NOT_IN_WHITELIST,
                    app=task.app,
                    task_id=task.id,
                    reason=auth.reason,
                )
                result.skipped.append({"task_id": task.id, "reason": "not_in_whitelist"})
                continue

            self._ensure_app_open(task.app)
            screen = self.device.inspect(task.app)

            risk_matched = False
            if self.humanizer is not None:
                risk = self.humanizer.observe_screen(
                    self.clock.now(), screen, task_id=task.id
                )
                risk_matched = risk.matched
                if risk.matched:
                    self.events.emit(
                        self.clock.now(),
                        machine_id,
                        RISK_HIT,
                        app=task.app,
                        task_id=task.id,
                        signals=list(risk.signals),
                        global_streak=risk.global_streak,
                    )
                if risk.halted:
                    self.events.emit(
                        self.clock.now(),
                        machine_id,
                        RISK_HALT,
                        app=task.app,
                        task_id=task.id,
                        signals=list(risk.signals),
                        reason="consecutive_risk_hits",
                    )
                    result.note = "risk_halt"
                    break

            if screen.needs_human:
                self._pause_app(machine_id, task.app, screen)
                result.skipped.append(
                    {"task_id": task.id, "reason": f"need_human:{screen.kind.value}"}
                )
                continue

            if screen.wants_external:
                self.events.emit(
                    self.clock.now(),
                    machine_id,
                    BLOCKED_EXTERNAL_INTENT,
                    app=task.app,
                    task_id=task.id,
                    target=screen.external_intent or screen.label,
                )
                result.skipped.append({"task_id": task.id, "reason": "blocked_external_intent"})
                continue

            if risk_matched:
                result.skipped.append({"task_id": task.id, "reason": "risk_hit"})
                continue

            if screen.kind is not ScreenKind.RECOGNIZED:
                self.events.emit(
                    self.clock.now(),
                    machine_id,
                    SKIPPED_UNKNOWN_UI,
                    app=task.app,
                    task_id=task.id,
                    screen=screen.label,
                )
                result.skipped.append({"task_id": task.id, "reason": "skipped_unknown_ui"})
                continue

            step = self._execute_task(machine_id, task)
            if step is None:
                result.skipped.append({"task_id": task.id, "reason": "withdraw_risk"})
                continue
            if step.ok:
                result.executed.append(task.id)
                result.coins += step.coins
                if self.humanizer is not None:
                    self.humanizer.note_success(task.id)
            else:
                result.skipped.append({"task_id": task.id, "reason": f"failed:{step.message}"})

        return result

    # ---------- 内部 ----------

    def _validate_machine(self, machine_id: str) -> None:
        production = int(self.cfg.get("farm.production_machines", 100))
        validate_machine_id(machine_id, production)

    def _plan_tasks(self, shift: Shift) -> list[TaskEntry]:
        tasks = self.whitelist.active_tasks()
        if shift.apps:
            tasks = [task for task in tasks if task.app in shift.apps]
        if self.humanizer is not None:
            # 每轮随机打散，不再固定"广告→直播→宝箱"；同时剔除风控冷却任务。
            tasks = self.humanizer.order_tasks(tasks, self.clock.now())
        if shift.max_tasks is not None:
            tasks = tasks[: shift.max_tasks]
        return tasks

    def _ensure_app_open(self, app: str) -> None:
        if app in self._opened_apps:
            return
        self.device.open_app(app)
        self._opened_apps.append(app)

    def _execute_task(self, machine_id: str, task: TaskEntry) -> StepResult | None:
        if task.kind == "withdraw":
            decision = plan_withdraw(
                self.balances.get(task.app, 0.0),
                self.cfg,
                day_total=self._withdraw_day_total.get(task.app, 0.0),
            )
            if decision.action == "noop":
                self.events.emit(
                    self.clock.now(),
                    machine_id,
                    WITHDRAW_REMIND,
                    app=task.app,
                    task_id=task.id,
                    amount=decision.amount,
                    reasons=list(decision.reasons),
                )
                return StepResult(ok=True, coins=0, outcome="noop")
            if decision.action == "remind":
                self.events.emit(
                    self.clock.now(),
                    machine_id,
                    WITHDRAW_REMIND,
                    app=task.app,
                    task_id=task.id,
                    amount=decision.amount,
                    reasons=list(decision.reasons),
                )
                return StepResult(ok=True, coins=0, outcome="remind")
            step = self.device.perform(task.app, task)
            classified = classify_result(step.outcome, self.cfg)
            if classified.action == "blocked":
                self.events.emit(
                    self.clock.now(),
                    machine_id,
                    WITHDRAW_BLOCKED,
                    app=task.app,
                    task_id=task.id,
                    reason=classified.reason,
                )
                self._pause_app(
                    machine_id,
                    task.app,
                    ScreenState(app=task.app, kind=ScreenKind.FACE, label=classified.reason),
                    extra_event=False,
                )
                self.events.emit(
                    self.clock.now(),
                    machine_id,
                    NEED_HUMAN,
                    app=task.app,
                    task_id=task.id,
                    reason=classified.reason,
                )
                return None
            if classified.action == "done":
                self._withdraw_day_total[task.app] = round(
                    self._withdraw_day_total.get(task.app, 0.0) + decision.amount, 2
                )
                self.events.emit(
                    self.clock.now(),
                    machine_id,
                    WITHDRAW_DONE,
                    app=task.app,
                    task_id=task.id,
                    amount=decision.amount,
                )
                return StepResult(ok=True, coins=0, outcome="done")
            self.events.emit(
                self.clock.now(),
                machine_id,
                TASK_FAILED,
                app=task.app,
                task_id=task.id,
                reason=classified.reason,
            )
            return step

        step = self.device.perform(task.app, task)
        if step.ok:
            self.events.emit(
                self.clock.now(),
                machine_id,
                TASK_DONE,
                app=task.app,
                task_id=task.id,
                coins=step.coins,
            )
        else:
            self.events.emit(
                self.clock.now(),
                machine_id,
                TASK_FAILED,
                app=task.app,
                task_id=task.id,
                reason=step.message or "unknown",
            )
        return step

    def _pause_app(
        self,
        machine_id: str,
        app: str,
        screen: ScreenState,
        *,
        extra_event: bool = True,
    ) -> None:
        """验证码/人脸/掉登录/提现风控：暂停该 App + need_human 报警（带机器号）。"""
        if app not in self._paused_apps:
            self._paused_apps.add(app)
            self.device.close_app(app)
            self.events.emit(
                self.clock.now(),
                machine_id,
                APP_PAUSED,
                app=app,
                reason=screen.kind.value,
            )
        if extra_event:
            self.events.emit(
                self.clock.now(),
                machine_id,
                NEED_HUMAN,
                app=app,
                reason=screen.kind.value,
                label=screen.label,
            )

    def _pause_and_wait(self, machine_id: str, decision: TierDecision) -> bool:
        """pause 档：停副屏、关副屏内 App；冷却后探测，恢复则自动续跑。"""
        cooldown = int(self.cfg.get("tiers.pause_cooldown_sec", 120))
        max_checks = int(self.cfg.get("tiers.pause_max_resume_checks", 8))
        self.events.emit(
            self.clock.now(),
            machine_id,
            TIER_PAUSE,
            reasons=list(decision.reasons),
        )
        self.device.suspend_secondary()
        for app in list(self._opened_apps):
            self.device.close_app(app)
        self._opened_apps.clear()

        for _ in range(max_checks):
            self.clock.sleep(cooldown)
            sample = self.health_provider()
            if decide_tier(sample, self.cfg).tier is not Tier.PAUSE:
                self.device.resume_secondary()
                self.events.emit(self.clock.now(), machine_id, TIER_RESUMED)
                return True

        self.events.emit(
            self.clock.now(),
            machine_id,
            TIER_PAUSE_TIMEOUT,
            checks=max_checks,
        )
        self.events.emit(
            self.clock.now(),
            machine_id,
            NEED_HUMAN,
            reason="pause_timeout",
            checks=max_checks,
        )
        return False
