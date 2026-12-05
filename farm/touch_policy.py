"""全仓库断言：触摸节奏必须由拟人引擎驱动。

DoD 第 4 条：不允许写死的固定节奏 ``sleep(`` 常量驱动触摸，也不允许在
业务代码里出现固定坐标连点。引擎本身（``farm/humanize.py``）和其触摸
适配层（``farm/humanize_device.py``）例外；测试也例外。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterator

SKIP_DIRS = {".git", "__pycache__", "artifacts", "node_modules", "out", ".venv"}
ENGINE_FILES = {
    "farm/humanize.py",
    "farm/humanize_device.py",
    "farm/touch_policy.py",
}
PY_SLEEP_CONST = re.compile(r"\b(?:time\.sleep|clock\.sleep)\(\s*[0-9]")
DIRECT_INPUT_TOUCH = re.compile(r"\binput\b[^\n]*\b(?:swipe|tap)\b")
FIXED_SWIPE_COORDS = re.compile(r"\bswipe\s+\d+\s+\d+")
FIXED_RHYTHM_SLEEP = re.compile(r"sleep\s+\$\(\(\s*[A-Z_]*TICK[^\n]*RANDOM")


def iter_source_files(root: str | Path) -> Iterator[Path]:
    base = Path(root)
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(base).parts):
            continue
        if path.suffix in {".py", ".sh", ".bash"}:
            yield path


def _rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def scan_fixed_touch(root: str | Path) -> list[str]:
    base = Path(root)
    violations: list[str] = []
    for path in iter_source_files(base):
        rel = _rel(path, base)
        if rel in ENGINE_FILES:
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        is_test = rel.startswith("tests/") or "/tests/" in rel
        for number, line in enumerate(lines, 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if path.suffix == ".py":
                if is_test:
                    continue
                if PY_SLEEP_CONST.search(line):
                    violations.append(
                        f"{rel}:{number}: fixed_sleep 常量驱动等待，必须交给拟人引擎"
                    )
                if DIRECT_INPUT_TOUCH.search(line) or FIXED_SWIPE_COORDS.search(line):
                    violations.append(
                        f"{rel}:{number}: fixed_touch 直接拼 input 触摸，必须走拟人引擎"
                    )
            elif path.suffix in {".sh", ".bash"}:
                if DIRECT_INPUT_TOUCH.search(line):
                    violations.append(
                        f"{rel}:{number}: shell_fixed_touch 直接 input swipe/tap，必须走拟人引擎 CLI"
                    )
                if FIXED_SWIPE_COORDS.search(line):
                    violations.append(
                        f"{rel}:{number}: shell_fixed_coords 固定坐标滑动，必须由引擎计算"
                    )
                if FIXED_RHYTHM_SLEEP.search(line):
                    violations.append(
                        f"{rel}:{number}: shell_fixed_rhythm TICK+RANDOM 固定节奏，必须由引擎给等待"
                    )
    return violations
