"""提现策略。

两种模式：
- ``remind_only``：只攒金额并提醒，绝不自动点提现。
- ``daily_small_auto``：每日小额自动提现，受单日上限约束。

红线：遇到人脸 / 短信验证 / 风控 → 立即停止 + ``need_human`` 报警，不重试。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from .config import Config


class WithdrawMode(str, Enum):
    REMIND_ONLY = "remind_only"
    DAILY_SMALL_AUTO = "daily_small_auto"


@dataclass(frozen=True)
class WithdrawDecision:
    # remind / auto_withdraw / noop
    action: str
    amount: float
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class WithdrawResult:
    # done / blocked / retry
    action: str
    need_human: bool = False
    reason: str = ""


def _mode(cfg: Config) -> WithdrawMode:
    raw = str(cfg.get("withdraw.mode", "remind_only"))
    try:
        return WithdrawMode(raw)
    except ValueError as exc:
        raise ValueError(f"未知提现模式: {raw!r}") from exc


def plan_withdraw(
    balance: float,
    cfg: Config,
    *,
    day_total: float = 0.0,
) -> WithdrawDecision:
    """按模式给出本次提现动作，金额精确到分。"""
    balance = round(float(balance), 2)
    day_total = round(float(day_total), 2)
    min_amount = float(cfg.get("withdraw.min_remind_amount", 0.3))
    mode = _mode(cfg)

    if balance <= 0:
        return WithdrawDecision("noop", 0.0, ("zero_balance",))
    if balance < min_amount:
        return WithdrawDecision("noop", 0.0, (f"below_min:{balance}<{min_amount}",))

    if mode is WithdrawMode.REMIND_ONLY:
        return WithdrawDecision("remind", balance, ("mode_remind_only",))

    cap = float(cfg.get("withdraw.daily_small_amount_max", 1.0))
    remaining = round(cap - day_total, 2)
    if remaining <= 0:
        return WithdrawDecision(
            "remind",
            balance,
            (f"daily_cap_reached:{day_total}>={cap}",),
        )
    amount = min(balance, remaining)
    if amount < min_amount:
        return WithdrawDecision(
            "remind",
            balance,
            (f"auto_amount_below_min:{amount}<{min_amount}",),
        )
    return WithdrawDecision(
        "auto_withdraw",
        round(amount, 2),
        (f"daily_cap:{cap}", f"day_total:{day_total}"),
    )


def classify_result(outcome: str, cfg: Config) -> WithdrawResult:
    """把设备返回的结果映射为 done / blocked / retry。"""
    normalized = (outcome or "").strip().lower()
    risk_signals = {
        str(item).strip().lower()
        for item in cfg.get("withdraw.risk_signals", ["face", "sms", "risk_control"])
    }
    if normalized in {"success", "done", "ok"}:
        return WithdrawResult("done", reason="success")
    if normalized in risk_signals or any(sig in normalized for sig in risk_signals):
        return WithdrawResult(
            "blocked",
            need_human=True,
            reason=f"withdraw_risk:{normalized or 'unknown'}",
        )
    return WithdrawResult("retry", reason=f"withdraw_failed:{normalized or 'unknown'}")
