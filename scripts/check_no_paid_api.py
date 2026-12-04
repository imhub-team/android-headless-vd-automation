#!/usr/bin/env python3
"""DoD 第 8 条：全仓库 grep 断言，禁止付费识别 API / 云端识别凭据。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from farm.policy import scan_no_paid_api  # noqa: E402


def main() -> int:
    violations = scan_no_paid_api(ROOT)
    if violations:
        print("[policy] FAILED: 发现付费识别 API / 云端凭据：", file=sys.stderr)
        for item in violations:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print("[policy] OK: 未发现付费识别 API 或云端识别凭据")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
