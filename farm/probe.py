"""探路者（探路机 000）工具链。

职责：把一次"按路径打开极速版 → 扫任务入口"的观察结果，按业务规则分成四类：
1. 老任务连续 N 天 0 收益 → ``auto_retire``（只建议摘除，不自动改白名单）；
2. 新增轻任务（刷视频 / 签到 / 开宝箱）→ ``candidate_gray``（1 台灰度 1~2 天）；
3. 新 App → ``candidate_new_app``（只产出候选，绝不自动接入）；
4. 带广告 / 跳转 / 下载风险 → ``candidate_risk``（候选 + 风险说明，人工拍板）。

输出 md + json 两份对照清单。真机抓帧/OCR 由 ``ProbeDevice`` 适配层提供，
本模块的离线夹具（``config/probe_catalog.json``）只用于骨架自测，不代表真机结论。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Protocol

from .config import Config
from .tiers import LIGHT_KINDS

PROBE_MACHINE = "000"

ACTION_KEEP = "keep"
ACTION_AUTO_RETIRE = "auto_retire"
ACTION_CANDIDATE_GRAY = "candidate_gray"
ACTION_CANDIDATE_NEW_APP = "candidate_new_app"
ACTION_CANDIDATE_RISK = "candidate_risk"

CONCLUSION_LABELS = {
    ACTION_KEEP: "保留",
    ACTION_AUTO_RETIRE: "自动摘除",
    ACTION_CANDIDATE_GRAY: "候选·灰度",
    ACTION_CANDIDATE_NEW_APP: "候选·新 App（不自动接入）",
    ACTION_CANDIDATE_RISK: "候选·待人工拍板",
}


@dataclass(frozen=True)
class ProbeObservation:
    task_name: str
    entry_path: tuple[str, ...]
    expected_coins: int
    needs_ad: bool
    external_risk: bool
    kind: str
    days_zero_revenue: int = 0
    is_new_task: bool = False
    is_new_app: bool = False
    risk_notes: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "ProbeObservation":
        raw_path = raw.get("entry_path", raw.get("path", []))
        if isinstance(raw_path, str):
            path = tuple(part.strip() for part in raw_path.split(">") if part.strip())
        else:
            path = tuple(str(part).strip() for part in raw_path if str(part).strip())
        if not path:
            raise ValueError(f"探路条目缺少入口路径: {raw!r}")
        return cls(
            task_name=str(raw["task_name"]).strip(),
            entry_path=path,
            expected_coins=int(raw.get("expected_coins", 0)),
            needs_ad=bool(raw.get("needs_ad", False)),
            external_risk=bool(raw.get("external_risk", False)),
            kind=str(raw.get("kind", "")).strip(),
            days_zero_revenue=int(raw.get("days_zero_revenue", 0)),
            is_new_task=bool(raw.get("is_new_task", False)),
            is_new_app=bool(raw.get("is_new_app", False)),
            risk_notes=str(raw.get("risk_notes", "")).strip(),
        )


@dataclass(frozen=True)
class ProbeVerdict:
    action: str
    reasons: tuple[str, ...] = ()

    @property
    def conclusion(self) -> str:
        return CONCLUSION_LABELS[self.action]


@dataclass
class ProbeReport:
    app: str
    display_name: str
    package: str
    generated_at: str
    source: str
    entries: list[dict[str, Any]] = field(default_factory=list)

    @property
    def summary(self) -> dict[str, int]:
        counts = {
            ACTION_KEEP: 0,
            ACTION_AUTO_RETIRE: 0,
            ACTION_CANDIDATE_GRAY: 0,
            ACTION_CANDIDATE_NEW_APP: 0,
            ACTION_CANDIDATE_RISK: 0,
        }
        for entry in self.entries:
            counts[entry["action"]] += 1
        counts["total"] = len(self.entries)
        return counts

    @property
    def proposal(self) -> dict[str, Any]:
        """给人工审阅的变更建议；绝不自动写回白名单。"""
        return {
            "auto_retire": [
                entry["task_name"]
                for entry in self.entries
                if entry["action"] == ACTION_AUTO_RETIRE
            ],
            "candidates": [
                {
                    "task_name": entry["task_name"],
                    "action": entry["action"],
                    "conclusion": entry["conclusion"],
                }
                for entry in self.entries
                if entry["action"].startswith("candidate_")
            ],
            "note": "候选不会自动接入白名单；新 App 与带风险项必须人工拍板。",
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "app": self.app,
            "display_name": self.display_name,
            "package": self.package,
            "probe_machine": PROBE_MACHINE,
            "generated_at": self.generated_at,
            "source": self.source,
            "entries": list(self.entries),
            "summary": self.summary,
            "proposal": self.proposal,
        }

    def to_markdown(self) -> str:
        summary = self.summary
        lines = [
            f"# {self.display_name} 任务入口探路清单",
            "",
            f"- 探路机：`{PROBE_MACHINE}`（另加的一台，不参与回本账）",
            f"- App：{self.display_name}（`{self.package}`）",
            f"- 生成时间：{self.generated_at}",
            f"- 数据来源：{self.source}",
            "",
            "> 本清单由工具生成，只产出保留/摘除建议与候选，不会自动修改白名单。",
            "> 新 App 一律不自动接入；带广告、外跳、下载风险的条目必须人工拍板。",
            "",
            "| 任务名 | 入口路径 | 预期金币 | 需否广告 | 外跳风险 | 结论 |",
            "|---|---|---:|---|---|---|",
        ]
        for entry in self.entries:
            lines.append(
                "| {name} | {path} | {coins} | {ad} | {risk} | {conclusion} |".format(
                    name=entry["task_name"],
                    path=" → ".join(entry["entry_path"]),
                    coins=entry["expected_coins"],
                    ad="是" if entry["needs_ad"] else "否",
                    risk="有" if entry["external_risk"] else "无",
                    conclusion=entry["conclusion"],
                )
            )
        lines += [
            "",
            "## 分流汇总",
            "",
            f"- 保留：{summary[ACTION_KEEP]}",
            f"- 自动摘除（连续 N 天 0 收益）：{summary[ACTION_AUTO_RETIRE]}",
            f"- 候选·灰度：{summary[ACTION_CANDIDATE_GRAY]}",
            f"- 候选·新 App：{summary[ACTION_CANDIDATE_NEW_APP]}",
            f"- 候选·待人工：{summary[ACTION_CANDIDATE_RISK]}",
            "",
            "## 风险与建议",
            "",
        ]
        risky = [
            entry
            for entry in self.entries
            if entry["action"] != ACTION_KEEP or entry["risk_notes"]
        ]
        if not risky:
            lines.append("- 无")
        for entry in risky:
            reasons = "；".join(entry["reasons"]) or "无"
            note = entry["risk_notes"] or "无补充说明"
            lines.append(f"- **{entry['task_name']}**：{note}（依据：{reasons}）")
        lines += [
            "",
            "## 白名单变更建议（待人工确认）",
            "",
        ]
        retire = self.proposal["auto_retire"]
        candidates = self.proposal["candidates"]
        lines.append(f"- 建议摘除：{'、'.join(retire) if retire else '无'}")
        if candidates:
            for candidate in candidates:
                lines.append(
                    f"- 候选：{candidate['task_name']} → {candidate['conclusion']}"
                )
        else:
            lines.append("- 候选：无")
        lines.append("")
        return "\n".join(lines)


class ProbeDevice(Protocol):
    """真机探路适配层：负责按路径打开 App、抓帧、本地 OCR，返回观察结果。

    本仓库不内置真机实现；第 1 关把 VirtualDisplay 抓帧 + Tesseract 接进来即可。
    """

    def scan_entries(self, app: str, package: str) -> list[ProbeObservation]: ...


class ProbeRunner:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    def classify(self, observation: ProbeObservation) -> ProbeVerdict:
        zero_days = int(self.cfg.get("probe.zero_revenue_days", 3))
        reasons: list[str] = []

        if observation.is_new_app:
            if observation.risk_notes:
                reasons.append(observation.risk_notes)
            if observation.needs_ad or observation.external_risk:
                reasons.append("新 App 且存在广告/外跳/下载风险")
            reasons.append("新 App 只产出候选，绝不自动接入")
            return ProbeVerdict(ACTION_CANDIDATE_NEW_APP, tuple(reasons))

        if not observation.is_new_task and observation.days_zero_revenue >= zero_days:
            reasons.append(
                f"老任务连续 {observation.days_zero_revenue} 天 0 收益（阈值 {zero_days} 天）"
            )
            return ProbeVerdict(ACTION_AUTO_RETIRE, tuple(reasons))

        risk = observation.needs_ad or observation.external_risk or observation.kind == "rewarded_ad"
        if risk:
            if observation.needs_ad or observation.kind == "rewarded_ad":
                reasons.append("需要看激励广告")
            if observation.external_risk:
                reasons.append("存在拉起外部 App / 浏览器 / 下载的风险")
            if observation.risk_notes:
                reasons.append(observation.risk_notes)
            reasons.append("只产出候选 + 风险说明，人工拍板")
            return ProbeVerdict(ACTION_CANDIDATE_RISK, tuple(reasons))

        if observation.is_new_task and observation.kind in LIGHT_KINDS:
            reasons.append("新增轻任务，先 1 台灰度 1~2 天")
            return ProbeVerdict(ACTION_CANDIDATE_GRAY, tuple(reasons))

        if observation.is_new_task:
            reasons.append("新增任务但不是轻任务，需人工确认")
            return ProbeVerdict(ACTION_CANDIDATE_RISK, tuple(reasons))

        reasons.append("在产任务，收益与风险均正常")
        return ProbeVerdict(ACTION_KEEP, tuple(reasons))

    def run(
        self,
        app: str,
        display_name: str,
        package: str,
        observations: Iterable[ProbeObservation],
        *,
        source: str,
        generated_at: datetime | None = None,
    ) -> ProbeReport:
        stamp = (generated_at or datetime.now()).isoformat(timespec="seconds")
        entries: list[dict[str, Any]] = []
        for obs in observations:
            verdict = self.classify(obs)
            entries.append(
                {
                    "task_name": obs.task_name,
                    "entry_path": list(obs.entry_path),
                    "expected_coins": obs.expected_coins,
                    "needs_ad": obs.needs_ad,
                    "external_risk": obs.external_risk,
                    "kind": obs.kind,
                    "days_zero_revenue": obs.days_zero_revenue,
                    "is_new_task": obs.is_new_task,
                    "is_new_app": obs.is_new_app,
                    "risk_notes": obs.risk_notes,
                    "action": verdict.action,
                    "conclusion": verdict.conclusion,
                    "reasons": list(verdict.reasons),
                }
            )
        return ProbeReport(
            app=app,
            display_name=display_name,
            package=package,
            generated_at=stamp,
            source=source,
            entries=entries,
        )

    def run_on_device(
        self,
        device: ProbeDevice,
        app: str,
        display_name: str,
        package: str,
        *,
        generated_at: datetime | None = None,
    ) -> ProbeReport:
        """从真机适配层拿到观察结果后走同一套分类与渲染。"""
        observations = device.scan_entries(app, package)
        return self.run(
            app=app,
            display_name=display_name,
            package=package,
            observations=observations,
            source="device",
            generated_at=generated_at,
        )


def load_catalog(path: str | Path) -> dict[str, Any]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"探路夹具根节点必须是对象: {path}")
    return raw


def build_report_from_catalog(
    catalog: dict[str, Any],
    app: str,
    cfg: Config,
    *,
    generated_at: datetime | None = None,
) -> ProbeReport:
    if app not in catalog:
        raise KeyError(f"夹具中没有 App: {app}")
    raw = catalog[app]
    observations = [ProbeObservation.from_dict(item) for item in raw.get("entries", [])]
    source = str(raw.get("source", "offline_fixture"))
    return ProbeRunner(cfg).run(
        app=app,
        display_name=str(raw.get("display_name", app)),
        package=str(raw.get("package", "")),
        observations=observations,
        source=source,
        generated_at=generated_at,
    )
