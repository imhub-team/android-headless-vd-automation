"""三档降级判定。

输入一次健康采样（温度 / 内存占用 / 卡顿），输出 ``full`` / ``safe`` / ``pause``。
阈值全部来自配置，不在代码里写死。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .config import Config

# 三档允许的任务类型。
# safe 明确包含：刷视频、关弹窗、签到、开宝箱；明确排除激励广告。
FULL_KINDS: frozenset[str] = frozenset(
    {
        "watch_video",
        "close_popup",
        "sign_in",
        "open_chest",
        "rewarded_ad",
        "withdraw",
    }
)
SAFE_KINDS: frozenset[str] = frozenset({"watch_video", "close_popup", "sign_in", "open_chest"})
LIGHT_KINDS: frozenset[str] = frozenset({"watch_video", "sign_in", "open_chest", "close_popup"})


class Tier(str, Enum):
    FULL = "full"
    SAFE = "safe"
    PAUSE = "pause"


@dataclass(frozen=True)
class HealthSample:
    """一次手机健康采样。lag_ms 为可选的主屏/副屏卡顿指标。"""

    temp_c: float
    mem_used_pct: float
    lag_ms: float = 0.0

    def __post_init__(self) -> None:
        if self.temp_c < 0 or self.temp_c > 120:
            raise ValueError(f"温度读数不合理: {self.temp_c}")
        if self.mem_used_pct < 0 or self.mem_used_pct > 100:
            raise ValueError(f"内存占用读数不合理: {self.mem_used_pct}")
        if self.lag_ms < 0:
            raise ValueError(f"卡顿读数不合理: {self.lag_ms}")


@dataclass(frozen=True)
class TierDecision:
    tier: Tier
    reasons: tuple[str, ...] = field(default_factory=tuple)
    metrics: dict[str, Any] = field(default_factory=dict)

    @property
    def allows_rewarded_ad(self) -> bool:
        return self.tier is Tier.FULL


def decide_tier(sample: HealthSample, cfg: Config) -> TierDecision:
    """按配置阈值判档。

    规则（``>`` 为越界，等于阈值仍算在该档内）：
    - 温度/内存/卡顿任一超过 safe 上限 → pause
    - 全部不超过 full 上限 → full
    - 其余 → safe
    """
    full = cfg.section("tiers.full")
    safe = cfg.section("tiers.safe")

    full_temp = float(full["max_temp_c"])
    full_mem = float(full["max_mem_pct"])
    full_lag = float(full["max_lag_ms"])
    safe_temp = float(safe["max_temp_c"])
    safe_mem = float(safe["max_mem_pct"])
    safe_lag = float(safe["max_lag_ms"])
    if safe_temp < full_temp or safe_mem < full_mem or safe_lag < full_lag:
        raise ValueError("safe 档阈值不能低于 full 档阈值")

    metrics = {
        "temp_c": sample.temp_c,
        "mem_used_pct": sample.mem_used_pct,
        "lag_ms": sample.lag_ms,
    }
    reasons: list[str] = []

    if sample.temp_c > safe_temp:
        reasons.append(f"temp_over_safe:{sample.temp_c}>{safe_temp}")
    if sample.mem_used_pct > safe_mem:
        reasons.append(f"mem_over_safe:{sample.mem_used_pct}>{safe_mem}")
    if sample.lag_ms > safe_lag:
        reasons.append(f"lag_over_safe:{sample.lag_ms}>{safe_lag}")
    if reasons:
        return TierDecision(Tier.PAUSE, tuple(reasons), metrics)

    if sample.temp_c > full_temp:
        reasons.append(f"temp_over_full:{sample.temp_c}>{full_temp}")
    if sample.mem_used_pct > full_mem:
        reasons.append(f"mem_over_full:{sample.mem_used_pct}>{full_mem}")
    if sample.lag_ms > full_lag:
        reasons.append(f"lag_over_full:{sample.lag_ms}>{full_lag}")
    if reasons:
        return TierDecision(Tier.SAFE, tuple(reasons), metrics)

    return TierDecision(Tier.FULL, tuple(), metrics)


def allowed_kinds(tier: Tier) -> frozenset[str]:
    if tier is Tier.FULL:
        return FULL_KINDS
    if tier is Tier.SAFE:
        return SAFE_KINDS
    return frozenset()
