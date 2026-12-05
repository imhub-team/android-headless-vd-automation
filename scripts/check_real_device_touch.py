#!/usr/bin/env python3
"""断言真机执行脚本（day_cruise / safe_run）的触摸全部走拟人引擎。

``artifacts/day-run`` / ``artifacts/safe-run`` 是部署机上的运行时脚本，默认
不随仓库分发；如果它们存在，就必须满足：

1. 触摸包装函数（tap/swipe/drag/drag_up/drag_down）内部调用
   ``HumanizeRuntime.tap/swipe/drag``，不得自己拼底层触摸命令；
2. 触摸包装函数内不得出现固定 ``time.sleep(<常量>)`` 来驱动下一次触摸；
3. 直接构造底层触摸命令的字符串一律失败。

不在干净 checkout 上强行要求这些文件存在；存在即检查，缺失则明确打印 SKIP。
"""

from __future__ import annotations

import ast
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIRS = (ROOT / "artifacts" / "day-run", ROOT / "artifacts" / "safe-run")
TOUCH_FUNCS = {"tap", "swipe", "drag", "drag_up", "drag_down", "_safe_scroll"}
ENGINE_CALLS = {"tap", "swipe", "drag"}
ENGINE_NAMES = {"tap", "swipe", "drag", "drag_up", "drag_down"}
INPUT_TOUCH = re.compile(
    r"\binput\b[^\n]*\b(?:"
    r"tap|swipe|motionevent)\b"
)


def _paths() -> list[Path]:
    raw = os.environ.get("FARM_REAL_SCRIPTS")
    if raw:
        return [Path(item) for item in raw.split(os.pathsep) if item.strip()]
    found: list[Path] = []
    for directory in DEFAULT_DIRS:
        if directory.is_dir():
            found.extend(sorted(directory.glob("*.py")))
    return found


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def _string_values(node: ast.AST) -> list[str]:
    values: list[str] = []
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            values.append(child.value)
    return values


def _check_function(name: str, node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    problems: list[str] = []
    calls_engine = False
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            called = _call_name(child)
            if called in ENGINE_CALLS:
                calls_engine = True
            if name in TOUCH_FUNCS and (
                called in {"sleep"}
                or (
                    isinstance(child.func, ast.Attribute)
                    and child.func.attr == "sleep"
                    and isinstance(child.func.value, ast.Name)
                    and child.func.value.id == "time"
                )
            ):
                problems.append(
                    f"{name}(): 触摸包装函数内使用固定 sleep，必须由引擎给 wait"
                )
            if name in TOUCH_FUNCS:
                joined = " ".join(_string_values(child))
                if INPUT_TOUCH.search(joined):
                    problems.append(f"{name}(): 触摸包装函数内直接拼 input 触摸命令")
        if isinstance(child, ast.Name) and child.id in ENGINE_NAMES and child.id != name:
            calls_engine = True
    if name in TOUCH_FUNCS and not calls_engine:
        problems.append(f"{name}(): 未调用 HumanizeRuntime.tap/swipe/drag")
    return problems


def check_file(path: Path) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return [f"{path}: 读取失败: {exc}"]
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError as exc:
        return [f"{path}: 语法错误: {exc}"]

    problems: list[str] = []
    if "real_runtime" not in text and "import day_cruise" not in text:
        problems.append(f"{path}: 未接入 farm.real_runtime")
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.split("#", 1)[0]
        if INPUT_TOUCH.search(stripped):
            problems.append(f"{path}:{number}: 直接构造 input 触摸命令")
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            problems.extend(f"{path}: {item}" for item in _check_function(node.name, node))
    return problems


def main() -> int:
    paths = _paths()
    if not paths:
        print("[real-touch] SKIP: 当前 checkout 没有 artifacts/day-run / safe-run 运行脚本")
        return 0
    problems: list[str] = []
    for path in paths:
        problems.extend(check_file(path))
    if problems:
        print("[real-touch] FAILED: 真机脚本仍存在固定节奏/固定坐标触摸：", file=sys.stderr)
        for item in problems:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print(f"[real-touch] OK: {len(paths)} 个真机脚本的触摸全部走拟人引擎")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
