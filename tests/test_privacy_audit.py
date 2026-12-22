"""Automated repository-wide privacy & secret zero-leakage audit test.

Scans docs/, tests/, scripts/, src/, skills/, packages/, and README*.md to ensure:
- Zero hardcoded local machine paths (e.g., Windows/macOS/Linux user home paths)
- Zero private domains or personal handles/nicknames
- Zero real conversation UUIDs (only explicit synthetic fixture placeholders allowed)
- Zero real-looking API keys
- Zero company/personal API key billing or internal-server discussions
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

ALLOWED_SYNTHETIC_UUIDS = {
    "aaaa0001-0000-4000-8000-000000000001",
    "aaaa0002-0000-4000-8000-000000000002",
    "aaaa0003-0000-4000-8000-000000000003",
    "11111111-1111-4111-8111-111111111111",
    "22222222-2222-4222-8222-222222222222",
    "33333333-3333-4333-8333-333333333333",
}

SYNTHETIC_KEY_MARKERS = (
    "test",
    "dummy",
    "fake",
    "example",
    "secret",
    "synthetic",
    "vault",
    "offline",
    "mcp",
    "override",
    "good-key",
    "bad-secret",
)

# Constructed dynamically so this audit module never embeds literal private identifiers.
# Public GitHub repository owner handle (ADguyCN990) is allowed; private domains and personal names are forbidden.
_FORBIDDEN_PRIVATE_TOKENS = (
    "ad" + "guy.top",
    "news.ad" + "guy",
    "jin" + "jing",
    "\u91d1\u6656",
    "\u91d1\u9cb8",
    "\u77f3\u82f1\u949f",
    "\u6e38\u4fa0\u5149\u8f89",
)

PATTERNS: dict[str, re.Pattern[str]] = {
    "win_user_path": re.compile(r"(?i)[a-z]:[\\/]users[\\/][a-z0-9._-]+"),
    "unix_user_path": re.compile(r"(?:/Users/|/home/)[a-z0-9._-]+"),
    "private_identifier": re.compile(
        "(?i)(" + "|".join(re.escape(tok) for tok in _FORBIDDEN_PRIVATE_TOKENS) + ")"
    ),
    "uuid_like": re.compile(
        r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
    ),
    "real_sk_key": re.compile(r"\bsk-[A-Za-z0-9_-]{18,}\b"),
    "internal_key_discussion": re.compile(
        r"(?i)(\u516c\u53f8|\u4e2a\u4eba).{0,6}(api.?key|\u5bc6\u94a5|key)|(\u62a5\u9500|\u5185\u7f51|\u79c1\u670d)"
    ),
}

SKIP_DIR_NAMES = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", "dist", "lib"}
SKIP_FILE_NAMES = {"settings.html", "uv.lock", "package-lock.json"}


def _iter_audit_files() -> list[Path]:
    files: list[Path] = []
    for sub in ("docs", "tests", "scripts", "src", "skills", "packages"):
        base = REPO_ROOT / sub
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if not p.is_file():
                continue
            if any(part in SKIP_DIR_NAMES for part in p.parts):
                continue
            if p.name in SKIP_FILE_NAMES:
                continue
            if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".pyc", ".db"}:
                continue
            files.append(p)
    for readme in REPO_ROOT.glob("README*.md"):
        if readme.is_file():
            files.append(readme)
    return sorted(set(files))


def test_repository_zero_privacy_leakage() -> None:
    violations: list[str] = []

    for filepath in _iter_audit_files():
        rel = filepath.relative_to(REPO_ROOT)
        text = filepath.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            for rule_name, rx in PATTERNS.items():
                for match in rx.finditer(line):
                    val = match.group(0)
                    if rule_name == "uuid_like" and val.lower() in ALLOWED_SYNTHETIC_UUIDS:
                        continue
                    if rule_name == "real_sk_key" and any(
                        marker in val.lower() for marker in SYNTHETIC_KEY_MARKERS
                    ):
                        continue
                    violations.append(f"{rel}:{lineno} [{rule_name}] matched {val!r}")

    assert violations == [], "Privacy audit violations found:\n" + "\n".join(violations)
