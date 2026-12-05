#!/usr/bin/env python3
"""DoD 第 4 条：全仓库断言触摸必须走拟人引擎。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from farm.touch_policy import scan_fixed_touch  # noqa: E402


def main() -> int:
    violations = scan_fixed_touch(ROOT)
    if violations:
        print("[touch-policy] FAILED: 发现固定节奏/固定坐标触摸：", file=sys.stderr)
        for item in violations:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print("[touch-policy] OK: 触摸节奏/坐标全部由拟人引擎产出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
