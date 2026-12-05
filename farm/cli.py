"""命令行入口。

示例：
    python3 -m farm.cli probe --app all
    python3 -m farm.cli report --date 2026-12-04
    python3 -m farm.cli tier --temp 39 --mem 72
    python3 -m farm.cli version --action status
    python3 -m farm.cli plan --machine 001
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from .config import Config, ConfigError, REPO_ROOT
from .device import SimulatedDevice
from .events import EventLog
from .executor import Executor, MachineIdError
from .humanize import (
    ActionLogger,
    HumanizeConfig,
    HumanizeEngine,
    HumanizeError,
    dry_run,
    summarize_jsonl,
    summary_markdown,
)
from .probe import build_report_from_catalog, load_catalog
from .real_runtime import resolve_enabled
from .report import (
    ReportError,
    build_daily_report,
    load_payload,
    push_to_feishu,
    write_report,
)
from .schedule import Schedule
from .tiers import HealthSample, decide_tier
from .versioning import (
    VersionError,
    VersionManager,
    VersionMetrics,
)
from .whitelist import Whitelist, WhitelistError

CONFIG_PATH = REPO_ROOT / "config" / "farm.json"
CATALOG_PATH = REPO_ROOT / "config" / "probe_catalog.json"
SCHEDULE_PATH = REPO_ROOT / "config" / "schedule.json"
VERSIONS_PATH = REPO_ROOT / "config" / "versions.json"
REPORT_INPUT_PATH = REPO_ROOT / "examples" / "daily_input.json"
ARTIFACTS_DIR = REPO_ROOT / "artifacts"


def _parse_now(value: str | None) -> datetime:
    if not value:
        return datetime.now()
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise SystemExit(f"--now 格式非法: {value!r}") from exc
    return moment


def _load_cfg(args: argparse.Namespace) -> Config:
    return Config.load(args.config)


def cmd_probe(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    catalog = load_catalog(args.catalog)
    apps = list(catalog.keys()) if args.app == "all" else [args.app]
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    now = _parse_now(args.now)
    if args.apply_auto_retire and args.app == "all" and args.whitelist:
        print(
            "[probe] --whitelist 只能配合单个 --app 使用；多 App 时请用各自默认白名单",
            file=sys.stderr,
        )
        return 1
    failures = 0
    for app in apps:
        try:
            whitelist_path = (
                Path(args.whitelist)
                if args.whitelist
                else REPO_ROOT / "config" / f"tasks.{app}.json"
            )
            whitelist = Whitelist.load(whitelist_path) if args.apply_auto_retire else None
            if whitelist is not None and whitelist.app != app:
                print(
                    f"[probe] 白名单 app={whitelist.app!r} 与 --app={app!r} 不匹配",
                    file=sys.stderr,
                )
                return 1
            report = build_report_from_catalog(
                catalog,
                app,
                cfg,
                generated_at=now,
                whitelist=whitelist,
            )
        except KeyError as exc:
            print(f"[probe] 跳过未知 App: {exc}", file=sys.stderr)
            failures += 1
            continue
        if whitelist is not None:
            whitelist.save(whitelist_path)
            retired = "、".join(item["task_name"] for item in report.auto_retire_applied)
            print(f"[probe] 自动摘除: {retired or '无'} -> {whitelist_path}")
            if report.auto_retire_unmatched:
                names = "、".join(
                    item["task_name"] for item in report.auto_retire_unmatched
                )
                print(f"[probe] 警告: 未匹配白名单未改动: {names}", file=sys.stderr)
        md_path = out_dir / f"probe-{app}.md"
        json_path = out_dir / f"probe-{app}.json"
        md_path.write_text(report.to_markdown(), encoding="utf-8")
        json_path.write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"[probe] {report.display_name}: {md_path}")
        print(f"[probe] {report.display_name}: {json_path}")
    return 1 if failures else 0


def cmd_report(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    payload = load_payload(args.input)
    if args.date:
        payload["date"] = args.date
    if args.now:
        payload["generated_at"] = _parse_now(args.now).isoformat(timespec="seconds")
    text = build_daily_report(payload, cfg)
    if args.out:
        target = Path(args.out)
    else:
        date = str(payload.get("date", "unknown")).replace("-", "")
        target = Path(args.out_dir) / f"daily-report-{date}.md"
    write_report(target, text)
    print(f"[report] {target}")
    if args.push:
        pushed = push_to_feishu(text, cfg)
        print(f"[report] feishu_push={'ok' if pushed else 'skipped(no webhook)'}")
    return 0


def cmd_tier(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    decision = decide_tier(
        HealthSample(temp_c=args.temp, mem_used_pct=args.mem, lag_ms=args.lag),
        cfg,
    )
    print(
        json.dumps(
            {
                "tier": decision.tier.value,
                "reasons": list(decision.reasons),
                "metrics": decision.metrics,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _load_versions(args: argparse.Namespace, cfg: Config) -> VersionManager:
    return VersionManager.load(args.state, cfg)


def cmd_version(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    manager = _load_versions(args, cfg)
    now = _parse_now(args.now)
    action = args.action

    if action == "status":
        print(json.dumps(manager.status(), ensure_ascii=False, indent=2))
        return 0

    if action == "propose":
        manager.propose(args.version, now)
    elif action == "gray":
        manager.start_gray(args.version, args.machine, now)
    elif action == "promote":
        manager.promote(args.version, now)
    elif action == "rollback":
        manager.rollback(args.reason, now, version=args.version or None)
    elif action == "evaluate":
        decision = manager.evaluate(
            VersionMetrics(
                revenue_drop_pct=args.revenue_drop,
                screen_jumps=args.jumps,
                lag_ms=args.lag,
            ),
            now,
        )
        print(json.dumps(decision.to_dict(), ensure_ascii=False, indent=2))
        if not args.dry_run:
            manager.save(args.state)
        return 0
    elif action == "tick":
        decision = manager.tick(now)
        print(json.dumps(decision.to_dict(), ensure_ascii=False, indent=2))
        if not args.dry_run:
            manager.save(args.state)
        return 0
    else:
        raise SystemExit(f"未知 action: {action}")

    if not args.dry_run:
        manager.save(args.state)
    print(json.dumps(manager.status(), ensure_ascii=False, indent=2))
    return 0


def cmd_humanize(args: argparse.Namespace) -> int:
    """拟人引擎：dry-run / 产出下一步动作 / 记录风控。"""
    cfg = _load_cfg(args)
    hcfg = HumanizeConfig.from_config(cfg)
    state_path = Path(args.state) if args.state else ARTIFACTS_DIR / "humanize" / "state.json"
    jsonl_path = Path(args.jsonl) if args.jsonl else ARTIFACTS_DIR / "humanize" / "actions.jsonl"
    out_dir = Path(args.out_dir)

    modes = [
        args.dry_run is not None,
        bool(args.next),
        args.risk is not None,
        args.summary is not None,
        bool(args.status),
    ]
    if sum(modes) != 1:
        raise SystemExit(
            "humanize 需要且只能指定一种模式：--dry-run / --next / --risk / --summary / --status"
        )

    enabled = resolve_enabled(cfg, getattr(args, "humanize_enabled", None))
    if not enabled and args.dry_run is None:
        print(
            "[humanize] disabled: humanize.enabled=false / FARM_HUMANIZE_ENABLED=0；"
            "拒绝产出触摸节奏（不会回退到固定 sleep）",
            file=sys.stderr,
        )
        return 2

    if args.dry_run is not None:
        result = dry_run(
            args.dry_run,
            hcfg,
            seed=args.seed,
            start=_parse_now(args.now) if args.now else None,
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path = out_dir / f"dry-run-{args.dry_run}s.json"
        md_path = out_dir / f"dry-run-{args.dry_run}s.md"
        json_path.write_text(
            json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        md_path.write_text(result.to_markdown(), encoding="utf-8")
        print(result.to_markdown())
        print(f"[humanize] dry-run: {json_path}")
        print(f"[humanize] dry-run: {md_path}")
        return 0 if result.ok else 1

    if args.summary is not None:
        summary = summarize_jsonl(args.summary, day=args.day)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        if args.out:
            target = Path(args.out)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(summary_markdown(summary), encoding="utf-8")
            print(f"[humanize] summary: {target}")
        return 0

    logger = ActionLogger(jsonl_path)
    engine = HumanizeEngine.load_state(hcfg, state_path, logger=logger)
    now = _parse_now(args.now)

    if args.status:
        print(json.dumps(engine.status(), ensure_ascii=False, indent=2))
        return 0

    if args.risk is not None:
        outcome = engine.note_risk(
            now,
            args.risk,
            task_id=args.task_id,
            page=args.page,
            coins_before=args.coins_before,
            coins_after=args.coins_after,
        )
        engine.save_state(state_path)
        print(json.dumps(outcome.to_dict(), ensure_ascii=False, indent=2))
        return 0

    action = engine.next_swipe(
        now,
        page=args.page,
        task_id=args.task_id,
        screen_height=args.screen_height,
        screen_width=args.screen_width,
        coins_before=args.coins_before,
        coins_after=args.coins_after,
    )
    engine.save_state(state_path)
    if args.format == "json":
        print(json.dumps(action.to_dict(), ensure_ascii=False, indent=2))
        return 0

    if action.kind == "risk_halt":
        print(f"HALT {action.reason or 'RISK_HALT'}")
    command = action.command(display=args.display)
    if command:
        prefix = "TAP" if action.kind == "tap" else "SWIPE"
        print(f"{prefix} {command}")
    print(f"WAIT {action.wait_s:.3f}")
    print(f"REASON {action.kind}")
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    whitelist_path = REPO_ROOT / "config" / f"tasks.{args.app}.json"
    whitelist = Whitelist.load(whitelist_path)
    schedule = Schedule.load(args.schedule)
    device = SimulatedDevice()
    humanizer = (
        HumanizeEngine(HumanizeConfig.from_config(cfg)) if args.humanize else None
    )
    executor = Executor(
        whitelist,
        schedule,
        cfg,
        device,
        events=EventLog(),
        balances={whitelist.app: args.balance},
        humanizer=humanizer,
    )
    result = executor.run_shift(args.machine, _parse_now(args.now))
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="farm", description="真机农场 v1 工具链")
    parser.add_argument("--config", default=str(CONFIG_PATH))
    sub = parser.add_subparsers(dest="command", required=True)

    probe = sub.add_parser("probe", help="生成探路清单（md + json）")
    probe.add_argument("--app", default="all", help="douyin / kuaishou / all")
    probe.add_argument("--catalog", default=str(CATALOG_PATH))
    probe.add_argument("--out-dir", default=str(ARTIFACTS_DIR))
    probe.add_argument("--now", default=None)
    probe.add_argument(
        "--apply-auto-retire",
        action="store_true",
        help="把 auto_retire 条目真正从白名单摘除并落盘（真机探路用）",
    )
    probe.add_argument(
        "--whitelist",
        default=None,
        help="配合 --apply-auto-retire 使用的单个白名单文件",
    )
    probe.set_defaults(func=cmd_probe)

    report = sub.add_parser("report", help="生成日报")
    report.add_argument("--input", default=str(REPORT_INPUT_PATH))
    report.add_argument("--date", default=None)
    report.add_argument("--now", default=None)
    report.add_argument("--out", default=None)
    report.add_argument("--out-dir", default=str(ARTIFACTS_DIR))
    report.add_argument("--push", action="store_true", help="推送到飞书（需 webhook）")
    report.set_defaults(func=cmd_report)

    tier = sub.add_parser("tier", help="按健康采样判档")
    tier.add_argument("--temp", type=float, required=True)
    tier.add_argument("--mem", type=float, required=True)
    tier.add_argument("--lag", type=float, default=0.0)
    tier.set_defaults(func=cmd_tier)

    version = sub.add_parser("version", help="版本机制")
    version.add_argument(
        "--action",
        required=True,
        choices=["status", "propose", "gray", "promote", "rollback", "evaluate", "tick"],
    )
    version.add_argument("--version", default="")
    version.add_argument("--machine", default="001")
    version.add_argument("--reason", default="")
    version.add_argument("--revenue-drop", type=float, default=0.0)
    version.add_argument("--jumps", type=int, default=0)
    version.add_argument("--lag", type=float, default=0.0)
    version.add_argument("--state", default=str(VERSIONS_PATH))
    version.add_argument("--now", default=None)
    version.add_argument("--dry-run", action="store_true")
    version.set_defaults(func=cmd_version)

    humanize = sub.add_parser(
        "humanize", help="拟人引擎：dry-run / 下一步动作 / 风控 / 日汇总"
    )
    humanize.add_argument(
        "--dry-run",
        nargs="?",
        const=3600,
        type=int,
        default=None,
        help="虚拟时钟模拟 N 秒（默认 3600），不 sleep、不碰真机",
    )
    humanize.add_argument("--next", action="store_true", help="产出下一步动作")
    humanize.add_argument("--risk", default=None, help="记录一次风控文案")
    humanize.add_argument("--summary", default=None, help="汇总指定 jsonl")
    humanize.add_argument("--day", default=None, help="只汇总某天（YYYY-MM-DD）")
    humanize.add_argument("--status", action="store_true", help="打印引擎状态")
    humanize.add_argument("--state", default=None, help="状态文件路径")
    humanize.add_argument("--jsonl", default=None, help="动作日志 jsonl 路径")
    humanize.add_argument("--out-dir", default=str(ARTIFACTS_DIR / "humanize"))
    humanize.add_argument("--out", default=None, help="--summary 的 markdown 输出")
    humanize.add_argument("--seed", type=int, default=None)
    humanize.add_argument("--now", default=None)
    humanize.add_argument("--display", type=int, default=None)
    humanize.add_argument("--screen-height", type=int, default=None)
    humanize.add_argument("--screen-width", type=int, default=None)
    humanize.add_argument("--page", default="feed")
    humanize.add_argument("--task-id", default="")
    humanize.add_argument("--coins-before", type=float, default=None)
    humanize.add_argument("--coins-after", type=float, default=None)
    humanize.add_argument("--format", choices=["shell", "json"], default="shell")
    humanize.add_argument(
        "--humanize",
        dest="humanize_enabled",
        action="store_true",
        default=None,
        help="强制启用拟人引擎（覆盖 humanize.enabled）",
    )
    humanize.add_argument(
        "--no-humanize",
        dest="humanize_enabled",
        action="store_false",
        help="关闭拟人引擎：--next/--risk/--status 直接失败，禁止固定节奏兜底",
    )
    humanize.set_defaults(func=cmd_humanize)

    plan = sub.add_parser("plan", help="用模拟设备跑一次班次（不接真机）")
    plan.add_argument("--machine", default="001")
    plan.add_argument("--app", default="douyin")
    plan.add_argument("--schedule", default=str(SCHEDULE_PATH))
    plan.add_argument("--balance", type=float, default=0.0)
    plan.add_argument("--now", default=None)
    plan.add_argument(
        "--humanize",
        action="store_true",
        help="用拟人引擎随机打散任务并接入风控自适应",
    )
    plan.set_defaults(func=cmd_plan)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (
        ConfigError,
        WhitelistError,
        VersionError,
        MachineIdError,
        HumanizeError,
        ReportError,
        ValueError,
        OSError,
    ) as exc:
        print(f"[farm] 失败: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
