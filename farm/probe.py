"""探路者（探路机 000）工具链。

职责：把一次"按路径打开极速版 → 扫任务入口"的观察结果，按业务规则分成四类：
1. 老任务连续 N 天 0 收益 → ``auto_retire``（自动从白名单摘除并落盘）；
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
from .whitelist import TaskEntry, Whitelist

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
    task_id: str = ""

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
            task_id=str(raw.get("task_id", raw.get("id", ""))).strip(),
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
    # 本次探路已执行的自动摘除（task_id/name/reason），以及未能匹配白名单的条目。
    auto_retire_applied: list[dict[str, Any]] = field(default_factory=list)
    auto_retire_unmatched: list[dict[str, Any]] = field(default_factory=list)
    gray_machines: int = 1
    gray_days: int = 2
    gray_target: str = "001"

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
        """分流后的变更计划：摘除可自动执行，候选绝不自动接入。"""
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
            "gray_plan": [
                {
                    "task_name": entry["task_name"],
                    "action": entry["action"],
                    "machines": self.gray_machines,
                    "days": self.gray_days,
                    "target_machine": self.gray_target,
                    "status": "pending_gray",
                }
                for entry in self.entries
                if entry["action"] == ACTION_CANDIDATE_GRAY
            ],
            "note": "auto_retire 会在提供白名单时自动摘除；候选不会自动接入，新 App 与带风险项必须人工拍板。",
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
            "auto_retire_applied": list(self.auto_retire_applied),
            "auto_retire_unmatched": list(self.auto_retire_unmatched),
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
            "> 本清单由工具生成；连续 N 天 0 收益的 auto_retire 条目在提供白名单时会自动摘除。",
            "> 候选不会自动接入白名单；新 App 与带广告、外跳、下载风险的条目必须人工拍板。",
        ]
        if self.source.startswith("offline_fixture"):
            lines.append(
                "> 离线夹具的自动摘除只写入本次自测的临时白名单副本，不回写仓库配置。"
            )
        lines += [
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
            "## 灰度计划",
            "",
        ]
        gray_plan = self.proposal["gray_plan"]
        if gray_plan:
            for plan in gray_plan:
                lines.append(
                    f"- **{plan['task_name']}**：先 {plan['machines']} 台"
                    f"（{plan['target_machine']}）灰度 {plan['days']} 天，通过后才全量"
                )
        else:
            lines.append("- 无")

        lines += [
            "",
            "## 白名单变更",
            "",
        ]
        retire = self.proposal["auto_retire"]
        candidates = self.proposal["candidates"]
        if self.auto_retire_applied:
            applied = "、".join(item["task_name"] for item in self.auto_retire_applied)
            lines.append(f"- 已自动摘除：{applied}")
        elif retire:
            lines.append(f"- 待执行自动摘除：{'、'.join(retire)}")
        else:
            lines.append("- 自动摘除：无")
        if self.auto_retire_unmatched:
            unmatched = "、".join(item["task_name"] for item in self.auto_retire_unmatched)
            lines.append(f"- 未能匹配白名单（未改动）：{unmatched}")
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
        whitelist: Whitelist | None = None,
    ) -> ProbeReport:
        stamp = (generated_at or datetime.now()).isoformat(timespec="seconds")
        entries: list[dict[str, Any]] = []
        for obs in observations:
            verdict = self.classify(obs)
            entries.append(
                {
                    "task_id": obs.task_id,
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
        report = ProbeReport(
            app=app,
            display_name=display_name,
            package=package,
            generated_at=stamp,
            source=source,
            entries=entries,
            gray_machines=int(self.cfg.get("probe.gray_machines", 1)),
            gray_days=int(self.cfg.get("probe.gray_days", 2)),
            gray_target=str(self.cfg.get("probe.gray_target_machine", "001")),
        )
        if whitelist is not None:
            self.apply_auto_retire(report, whitelist)
        return report

    @staticmethod
    def _find_task(whitelist: Whitelist, entry: dict[str, Any]) -> TaskEntry | None:
        """把探路条目映射回白名单任务；优先 task_id，其次入口路径，最后任务名。"""
        task_id = str(entry.get("task_id", "")).strip()
        if task_id:
            task = whitelist.get(task_id)
            if task is not None:
                return task
        path = tuple(str(part) for part in entry.get("entry_path", []))
        if path:
            for task in whitelist.tasks(include_inactive=True):
                if task.path == path:
                    return task
        name = str(entry.get("task_name", "")).strip()
        for task in whitelist.tasks(include_inactive=True):
            if task.name == name:
                return task
        return None

    def apply_auto_retire(
        self,
        report: ProbeReport,
        whitelist: Whitelist,
    ) -> list[dict[str, Any]]:
        """把 ``auto_retire`` 条目从白名单摘除（只改内存；落盘由 CLI 负责）。

        只有探路判定为老任务连续 N 天 0 收益的条目会走这里；
        候选（含新 App、带风险项）永远不会被加入白名单。
        """
        applied: list[dict[str, Any]] = []
        unmatched: list[dict[str, Any]] = []
        for entry in report.entries:
            if entry["action"] != ACTION_AUTO_RETIRE:
                continue
            task = self._find_task(whitelist, entry)
            if task is None:
                unmatched.append(
                    {
                        "task_id": entry.get("task_id", ""),
                        "task_name": entry["task_name"],
                        "reason": "not_found_in_whitelist",
                    }
                )
                continue
            if not task.retired_reason:
                reason = "auto_retire: " + "；".join(entry.get("reasons", []))
                whitelist.retire(task.id, reason)
            applied.append(
                {
                    "task_id": task.id,
                    "task_name": task.name,
                    "reason": task.retired_reason,
                }
            )
        report.auto_retire_applied = applied
        report.auto_retire_unmatched = unmatched
        return applied

    def run_on_device(
        self,
        device: ProbeDevice,
        app: str,
        display_name: str,
        package: str,
        *,
        generated_at: datetime | None = None,
        whitelist: Whitelist | None = None,
    ) -> ProbeReport:
        """从真机适配层拿到观察结果后走同一套分类与渲染。"""
        # 真机适配层可以选配 open_app；不实现也兼容（由 scan_entries 负责按路径打开并扫描）。
        opener = getattr(device, "open_app", None)
        if callable(opener):
            try:
                opener(app, package)
            except TypeError:
                opener(app)
        observations = device.scan_entries(app, package)
        return self.run(
            app=app,
            display_name=display_name,
            package=package,
            observations=observations,
            source="device",
            generated_at=generated_at,
            whitelist=whitelist,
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
    whitelist: Whitelist | None = None,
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
        whitelist=whitelist,
    )
