"""白名单：任务清单是唯一授权来源。

- 只有显式列在任务清单里的 ``task_id`` 才可能被授权。
- 清单外、已停用、已摘除的任务一律拒绝，并记 ``rejected_not_in_whitelist``。
- 本模块只提供 ``retire``（摘除），刻意不提供 ``add``：新任务只能走探路候选 + 人工拍板。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

VALID_KINDS = frozenset(
    {
        "watch_video",
        "close_popup",
        "sign_in",
        "open_chest",
        "rewarded_ad",
        "withdraw",
    }
)


class WhitelistError(ValueError):
    """白名单文件或任务定义非法。"""


@dataclass
class TaskEntry:
    id: str
    app: str
    name: str
    kind: str
    path: tuple[str, ...]
    expected_coins: int = 0
    needs_ad: bool = False
    external_risk: bool = False
    enabled: bool = True
    added_at: str = ""
    retired_reason: str = ""

    @classmethod
    def from_dict(cls, app: str, raw: dict[str, Any]) -> "TaskEntry":
        try:
            task_id = str(raw["id"]).strip()
            name = str(raw["name"]).strip()
            kind = str(raw["kind"]).strip()
            raw_path = raw.get("path", [])
        except KeyError as exc:
            raise WhitelistError(f"任务缺少字段 {exc.args[0]}: {raw!r}") from exc
        if not task_id or not name:
            raise WhitelistError(f"任务 id/name 不能为空: {raw!r}")
        if kind not in VALID_KINDS:
            raise WhitelistError(f"未知任务类型 {kind!r}（任务 {task_id}）")
        if isinstance(raw_path, str):
            path = tuple(part.strip() for part in raw_path.split(">") if part.strip())
        else:
            path = tuple(str(part).strip() for part in raw_path if str(part).strip())
        if not path:
            raise WhitelistError(f"任务 {task_id} 缺少入口路径")
        return cls(
            id=task_id,
            app=app,
            name=name,
            kind=kind,
            path=path,
            expected_coins=int(raw.get("expected_coins", 0)),
            needs_ad=bool(raw.get("needs_ad", False)),
            external_risk=bool(raw.get("external_risk", False)),
            enabled=bool(raw.get("enabled", True)),
            added_at=str(raw.get("added_at", "")),
            retired_reason=str(raw.get("retired_reason", "")),
        )

    @property
    def entry_path(self) -> str:
        return " > ".join(self.path)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "app": self.app,
            "name": self.name,
            "kind": self.kind,
            "path": list(self.path),
            "expected_coins": self.expected_coins,
            "needs_ad": self.needs_ad,
            "external_risk": self.external_risk,
            "enabled": self.enabled,
            "added_at": self.added_at,
            "retired_reason": self.retired_reason,
        }


@dataclass(frozen=True)
class WhitelistDecision:
    allowed: bool
    reason: str
    task: TaskEntry | None = None

    @property
    def is_unknown(self) -> bool:
        return self.reason == "not_in_whitelist"


class Whitelist:
    """单个 App 的任务白名单。"""

    def __init__(
        self,
        app: str,
        tasks: Iterable[TaskEntry],
        *,
        display_name: str = "",
        package: str = "",
    ):
        self.app = app
        self.display_name = display_name or app
        self.package = package
        self._tasks: dict[str, TaskEntry] = {}
        for task in tasks:
            if task.id in self._tasks:
                raise WhitelistError(f"任务 id 重复: {task.id}")
            self._tasks[task.id] = task

    @classmethod
    def load(cls, path: str | Path) -> "Whitelist":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise WhitelistError(f"白名单根节点必须是对象: {path}")
        app = str(raw.get("app", "")).strip()
        if not app:
            raise WhitelistError(f"白名单缺少 app 字段: {path}")
        tasks = [TaskEntry.from_dict(app, item) for item in raw.get("tasks", [])]
        return cls(
            app,
            tasks,
            display_name=str(raw.get("display_name", "")),
            package=str(raw.get("package", "")),
        )

    def tasks(self, *, include_inactive: bool = False) -> list[TaskEntry]:
        items = list(self._tasks.values())
        if not include_inactive:
            items = [t for t in items if t.enabled and not t.retired_reason]
        return items

    def active_tasks(self) -> list[TaskEntry]:
        return self.tasks()

    def get(self, task_id: str) -> TaskEntry | None:
        return self._tasks.get(task_id)

    def authorize(self, task_id: str) -> WhitelistDecision:
        task = self._tasks.get(task_id)
        if task is None:
            return WhitelistDecision(False, "not_in_whitelist", None)
        if task.retired_reason:
            return WhitelistDecision(False, "retired", task)
        if not task.enabled:
            return WhitelistDecision(False, "disabled", task)
        return WhitelistDecision(True, "ok", task)

    def retire(self, task_id: str, reason: str) -> TaskEntry:
        """把任务标记为摘除（内存操作；需要落盘时调用 ``save``）。"""
        task = self._tasks.get(task_id)
        if task is None:
            raise WhitelistError(f"任务不在白名单，无法摘除: {task_id}")
        task.retired_reason = reason
        task.enabled = False
        return task

    def save(self, path: str | Path) -> Path:
        """把当前白名单写回 JSON；只允许调用方在明确授权后使用。"""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return target

    def to_dict(self) -> dict[str, Any]:
        return {
            "app": self.app,
            "display_name": self.display_name,
            "package": self.package,
            "tasks": [task.to_dict() for task in self._tasks.values()],
        }
