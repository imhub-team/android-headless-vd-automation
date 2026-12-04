"""日报骨架：本地生成 markdown，可选推送到飞书。

推送默认关闭：只有显式传 ``push=True`` 且环境变量里配置了 webhook 才会发请求。
自测不会触发任何网络调用。
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .config import Config

FEISHU_HOSTS = {"open.feishu.cn", "open.larksuite.com"}


class ReportError(ValueError):
    pass


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _pct_change(current: float, previous: float) -> str:
    if previous <= 0:
        return "n/a"
    change = (current - previous) / previous * 100
    sign = "+" if change >= 0 else ""
    return f"{sign}{change:.1f}%"


def _probe_version_line(payload: dict[str, Any]) -> str:
    probe = payload.get("probe", {})
    version = payload.get("version", {})
    apps = probe.get("apps", [])
    candidates = int(probe.get("candidates", 0))
    gray = int(probe.get("gray", 0))
    retired = int(probe.get("auto_retired", 0))

    if version.get("gray"):
        version_part = f"版本 {version.get('current', '-')} 灰度中"
        machines = version.get("gray_machines", [])
        if machines:
            version_part += f"（{','.join(str(m) for m in machines)}）"
    else:
        version_part = f"版本 {version.get('current', '-')} 全量"
    version_part += f"，上一版 {version.get('previous') or '-'}"
    if version.get("monitor"):
        version_part += f"，{version['monitor']}"

    return (
        f"探路 {len(apps)} 个 App，候选 {candidates} 个（灰度 {gray} 个），"
        f"自动摘除 {retired} 个；{version_part}"
    )


def build_daily_report(payload: dict[str, Any], cfg: Config | None = None) -> str:
    """根据一份运行数据生成 markdown 日报。"""
    cfg = cfg or Config.from_dict()
    report_date = str(payload.get("date", "")).strip()
    if not report_date:
        raise ReportError("日报缺少 date")
    generated_at = str(payload.get("generated_at", "")).strip()

    fleet = payload.get("fleet", {})
    revenue = payload.get("revenue", {})
    tiers = payload.get("tiers", {})
    probe = payload.get("probe", {})
    version = payload.get("version", {})
    events = payload.get("events", {})
    alerts = payload.get("alerts", [])

    total = _as_float(revenue.get("total_cny", 0))
    yesterday = _as_float(revenue.get("yesterday_cny", 0))
    title = str(cfg.get("report.title", "真机农场日报"))

    lines = [
        f"# {title}（{report_date}）",
        "",
        f"- 生成时间：{generated_at or '-'}",
        f"- 机队：生产 {int(fleet.get('online', 0))}/{int(fleet.get('production', 0))} 在线；"
        f"探路机 {fleet.get('probe', '000')}（另加的一台，不计入回本账）",
    ]
    if payload.get("note"):
        lines.append(f"- 数据口径：{payload['note']}")
    lines += [
        "",
        "## 收益",
        "",
        f"- 当日总收益：¥{total:.2f}（昨日 ¥{yesterday:.2f}，环比 {_pct_change(total, yesterday)}）",
    ]
    by_app = revenue.get("by_app", {})
    if by_app:
        parts = [f"{name} ¥{_as_float(value):.2f}" for name, value in by_app.items()]
        lines.append(f"- 分 App：{'；'.join(parts)}")
    else:
        lines.append("- 分 App：无数据")

    lines += [
        "",
        "## 探路与版本",
        "",
        f"- 探路与版本：{_probe_version_line(payload)}",
    ]
    for app in probe.get("apps", []):
        lines.append(
            f"- 探路明细：{app.get('name', '-')}："
            f"候选 {int(app.get('candidates', 0))}，"
            f"自动摘除 {int(app.get('auto_retired', 0))}"
        )
    lines.append(
        f"- 版本明细：当前 {version.get('current', '-')}，"
        f"上一版 {version.get('previous') or '-'}，"
        f"灰度 {'是' if version.get('gray') else '否'}"
    )
    if version.get("rollback_reason"):
        lines.append(f"- 最近回滚：{version['rollback_reason']}")

    lines += [
        "",
        "## 降级与中断",
        "",
        f"- full {int(tiers.get('full', 0))} 台 / "
        f"safe {int(tiers.get('safe', 0))} 台 / "
        f"pause {int(tiers.get('pause', 0))} 台",
        "",
        "## 需要人工",
        "",
    ]
    if alerts:
        lines.extend(f"- {alert}" for alert in alerts)
    else:
        lines.append("- 无")

    lines += [
        "",
        "## 事件统计",
        "",
    ]
    if events:
        for name, count in sorted(events.items()):
            lines.append(f"- {name}: {int(count)}")
    else:
        lines.append("- 无")
    lines.append("")
    return "\n".join(lines)


def write_report(path: str | Path, text: str) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def push_to_feishu(
    text: str,
    cfg: Config,
    *,
    opener: Any | None = None,
) -> bool:
    """推送到飞书群机器人；未配置 webhook 时返回 False（不尝试联网）。"""
    env_name = str(cfg.get("report.feishu_webhook_env", "FARM_FEISHU_WEBHOOK"))
    webhook = os.environ.get(env_name, "").strip()
    if not webhook:
        return False
    host = urlparse(webhook).hostname or ""
    if host not in FEISHU_HOSTS:
        raise ReportError(f"webhook 域名不在飞书白名单内: {host!r}")

    body = json.dumps(
        {"msg_type": "text", "content": {"text": text}},
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        webhook,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    open_fn = opener or urllib.request.urlopen
    with open_fn(request, timeout=5) as response:  # noqa: S310 - 域名已白名单校验
        return 200 <= int(getattr(response, "status", 200)) < 300


def load_payload(path: str | Path) -> dict[str, Any]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ReportError(f"日报输入根节点必须是对象: {path}")
    return raw
