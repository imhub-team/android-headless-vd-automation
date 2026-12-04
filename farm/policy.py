"""仓库策略断言：禁止任何付费画面识别 API / 云端识别凭据。

画面识别只允许本地手段（抓帧 + Tesseract / 模板 / 本地模型）。本模块被
``scripts/check_no_paid_api.py`` 和单测共同调用，是 DoD 第 8 条的机器可验证实现。
"""

from __future__ import annotations

import re
from pathlib import Path

TEXT_SUFFIXES = {
    ".py",
    ".sh",
    ".bash",
    ".md",
    ".json",
    ".yaml",
    ".yml",
    ".java",
    ".txt",
    ".toml",
    ".conf",
    ".env",
    ".ini",
}

SKIP_DIRS = {
    ".git",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    "node_modules",
    "out",
    "dex",
}

# 自身包含规则字面量，扫描时跳过，避免自证其罪。
SELF_FILES = {"farm/policy.py", "scripts/check_no_paid_api.py"}

# 付费 OCR / 视觉识别服务端点（域名级）。
PAID_VISION_HOSTS = (
    "ocr.aliyuncs.com",
    "aip.baidubce.com",
    "ocr.tencentcloudapi.com",
    "api.tencentcloudapi.com",
    "vision.googleapis.com",
    "generativelanguage.googleapis.com",
    "api.openai.com",
    "api.anthropic.com",
    "api.mindee.net",
    "api.ocr.space",
    "api.mathpix.com",
    "api.cognitive.microsoft.com",
    "vision.azure.com",
    "api.tesseract-cloud.com",
)

CREDENTIAL_RE = re.compile(
    r"""(?ix)
    \b(api[_-]?key|secret[_-]?key|access[_-]?token|client[_-]?secret|app[_-]?secret)\b
    \s*[:=]\s*
    ['"][A-Za-z0-9_\-]{16,}['"]
    """
)

AUTH_HEADER_RE = re.compile(
    r"(?i)authorization\s*[:=]\s*['\"]?bearer\s+[A-Za-z0-9._\-]{8,}"
)


def iter_text_files(root: str | Path):
    base = Path(root)
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        # 扫描已知文本后缀；无后缀的脚本（如 vd-auto）也要覆盖。
        if path.suffix and path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if not path.suffix and path.stat().st_size > 512 * 1024:
            continue
        yield path


def scan_no_paid_api(root: str | Path) -> list[str]:
    """返回违规列表，空列表表示通过。"""
    base = Path(root)
    violations: list[str] = []
    for path in iter_text_files(base):
        rel = path.relative_to(base).as_posix()
        if rel in SELF_FILES:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            lowered = line.lower()
            for host in PAID_VISION_HOSTS:
                if host in lowered:
                    violations.append(f"{rel}:{lineno}: paid_endpoint:{host}")
            if CREDENTIAL_RE.search(line):
                violations.append(f"{rel}:{lineno}: cloud_credential")
            if AUTH_HEADER_RE.search(line):
                violations.append(f"{rel}:{lineno}: bearer_credential")
    return violations
