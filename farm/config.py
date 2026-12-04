"""配置加载：所有业务阈值均可配置，代码内只保留默认值。

配置文件为 JSON（见 ``config/farm.json``）。测试和调用方也可以用
``Config.from_dict`` 在内存里覆盖任意字段，不需要落盘。
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Mapping

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "farm.json"


class ConfigError(ValueError):
    """配置非法（缺字段、类型不对、窗口格式错误等）。"""


DEFAULTS: dict[str, Any] = {
    "farm": {
        "probe_machine": "000",
        "production_machines": 100,
        "display_size": "540x960",
    },
    "tiers": {
        # full：温度/内存/卡顿都在舒适区，跑全套任务
        "full": {"max_temp_c": 38.0, "max_mem_pct": 78.0, "max_lag_ms": 250.0},
        # safe：偏热/偏忙，只跑刷视频、关弹窗、签到、开宝箱，不碰激励广告
        # 超过 safe 的上限即进入 pause
        "safe": {"max_temp_c": 43.0, "max_mem_pct": 90.0, "max_lag_ms": 800.0},
        # pause 后的冷却与恢复探测
        "pause_cooldown_sec": 120,
        "pause_max_resume_checks": 8,
    },
    "probe": {
        # 老任务连续 N 天 0 收益 → auto_retire
        "zero_revenue_days": 3,
        # 新轻任务先灰度 1 台，观察 1~2 天
        "gray_machines": 1,
        "gray_days": 2,
        "gray_target_machine": "001",
    },
    "version": {
        "night_window_start": "03:00",
        "night_window_end": "04:00",
        # 灰度至少观察 24h 才允许转全量；最长 48h
        "gray_min_hours": 24.0,
        "gray_max_hours": 48.0,
        # 转全量后 24h 监控
        "monitor_hours": 24.0,
        "revenue_drop_pct": 20.0,
        "max_screen_jumps": 0,
        "max_lag_ms": 800.0,
    },
    "withdraw": {
        # remind_only：只攒提醒；daily_small_auto：每日小额自动
        "mode": "remind_only",
        "daily_small_amount_max": 1.0,
        "min_remind_amount": 0.3,
        "risk_signals": ["face", "sms", "risk_control", "captcha"],
    },
    "report": {
        "feishu_webhook_env": "FARM_FEISHU_WEBHOOK",
        "title": "真机农场日报",
    },
}


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """递归合并字典，override 优先。"""
    merged: dict[str, Any] = copy.deepcopy(dict(base))
    for key, value in override.items():
        if (
            key in merged
            and isinstance(merged[key], dict)
            and isinstance(value, Mapping)
        ):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


class Config:
    """点号路径读取的配置对象。"""

    def __init__(self, data: Mapping[str, Any]):
        self._data = copy.deepcopy(dict(data))

    @classmethod
    def from_dict(cls, overrides: Mapping[str, Any] | None = None) -> "Config":
        return cls(deep_merge(DEFAULTS, overrides or {}))

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        """加载 JSON 配置；文件不存在时使用内置默认值。"""
        cfg_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
        if not cfg_path.exists():
            return cls.from_dict()
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(f"无法读取配置 {cfg_path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"配置文件根节点必须是对象: {cfg_path}")
        return cls(deep_merge(DEFAULTS, raw))

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self._data
        for part in dotted.split("."):
            if not isinstance(node, Mapping) or part not in node:
                return default
            node = node[part]
        return node

    def require(self, dotted: str) -> Any:
        marker = object()
        value = self.get(dotted, marker)
        if value is marker:
            raise ConfigError(f"缺少配置项: {dotted}")
        return value

    def section(self, name: str) -> dict[str, Any]:
        value = self.get(name)
        if not isinstance(value, Mapping):
            raise ConfigError(f"配置节不是对象: {name}")
        return copy.deepcopy(dict(value))

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self._data)


def parse_clock(value: str) -> tuple[int, int]:
    """解析 ``HH:MM`` 为 (时, 分)。"""
    if not isinstance(value, str) or not re.fullmatch(r"\d{2}:\d{2}", value):
        raise ConfigError(f"时间格式必须是 HH:MM: {value!r}")
    hour, minute = (int(part) for part in value.split(":"))
    if hour > 23 or minute > 59:
        raise ConfigError(f"时间越界: {value!r}")
    return hour, minute
