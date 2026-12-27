#!/usr/bin/env python3
"""Deterministic PreToolUse safety-net & secret-guard hook for Claude Code 2.1.354+.

Reads Claude Code's PreToolUse JSON event from stdin.
- Exit 0: allow tool execution.
- Exit 2: deterministically block tool execution and explain why on stderr.

Protects against:
1. Destructive filesystem wipes (rm -rf /, rm -rf ~, rm -rf ., Remove-Item -Recurse -Force root)
2. Destructive Git history wipes (git reset --hard, git push --force main/master, git clean -fdx)
3. Credential / secret file reads or exfiltration (.env, id_rsa, .aws/credentials, curl/wget piping)
4. Optional --strict-ci guard against silent .github/workflows modifications
"""

from __future__ import annotations

import json
import os
import re
import sys
from typing import Any

DANGEROUS_BASH_RULES: list[tuple[str, re.Pattern[str], str]] = [
    (
        "DESTRUCTIVE_RM",
        re.compile(
            r"""(?:^|[;&|]\s*)(?:sudo\s+)?rm\s+(?:-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r|--recursive\s+--force)\s+(?:/\s*$|/\*|\.\s*$|~|"\$HOME"|\$HOME)(?:\s|$)"""
        ),
        "Blocked destructive recursive `rm -rf` targeting root, home, or current working directory.",
    ),
    (
        "DESTRUCTIVE_POWERSHELL_RM",
        re.compile(
            r"""Remove-Item\s+.*(?:-Recurse.*-Force|-Force.*-Recurse)\s+['"]?(?:[A-Za-z]:\\|\\|\.|~|\$HOME)['"]?(?:\s|$)""",
            re.IGNORECASE,
        ),
        "Blocked destructive PowerShell `Remove-Item -Recurse -Force` on root/home/current directory.",
    ),
    (
        "GIT_HARD_RESET",
        re.compile(r"""(?:^|[;&|]\s*)git\s+reset\s+--hard\b"""),
        "Blocked `git reset --hard` (irreversibly discards uncommitted work). Stash or review diffs first.",
    ),
    (
        "GIT_FORCE_PUSH_MAIN",
        re.compile(
            r"""(?:^|[;&|]\s*)git\s+push\s+(?:.*\s)?(?:--force|-f)(?:\s+.*)?\b(?:main|master)\b"""
        ),
        "Blocked force-push to protected branch (`main`/`master`). Use a feature branch or `--force-with-lease`.",
    ),
    (
        "GIT_CLEAN_ALL",
        re.compile(r"""(?:^|[;&|]\s*)git\s+clean\s+-[a-zA-Z]*f[a-zA-Z]*d[a-zA-Z]*x"""),
        "Blocked `git clean -fdx` (deletes ignored secrets, `.env`, and untracked artifacts).",
    ),
    (
        "SECRET_EXFIL_NETWORK",
        re.compile(
            r"""(?:curl|wget|nc|Invoke-WebRequest)\s+.*(?:\.env\b|id_rsa|id_ed25519|ANTHROPIC_API_KEY|AWS_SECRET|\.ssh/)""",
            re.IGNORECASE,
        ),
        "Blocked outbound network command referencing secrets, `.env`, SSH keys, or API keys.",
    ),
]

SENSITIVE_FILE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"""(?:^|[\\/])\.env(?:\.(?:local|prod|production|staging))?$""", re.IGNORECASE),
    re.compile(r"""(?:^|[\\/])\.ssh[\\/](?:id_rsa|id_ed25519|config)$""", re.IGNORECASE),
    re.compile(r"""(?:^|[\\/])\.aws[\\/]credentials$""", re.IGNORECASE),
    re.compile(r"""(?:^|[\\/])secrets?\.(?:json|ya?ml|toml|pem|key)$""", re.IGNORECASE),
]

CI_WORKFLOW_PATTERN = re.compile(r"""(?:^|[\\/])\.github[\\/]workflows[\\/]""", re.IGNORECASE)


def evaluate_tool_event(event: dict[str, Any], *, strict_ci: bool = False) -> tuple[bool, str, str]:
    """Evaluate a Claude Code PreToolUse event.

    Returns (allowed, rule_id, reason).
    """
    tool_name = str(event.get("tool_name") or event.get("tool") or "").strip()
    tool_input = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}

    # 1. Bash / Shell command inspection
    if tool_name.lower() in {"bash", "shell", "run_command", "terminal"}:
        cmd = str(tool_input.get("command") or tool_input.get("cmd") or "").strip()
        for rule_id, pattern, reason in DANGEROUS_BASH_RULES:
            if pattern.search(cmd):
                return False, rule_id, reason
        return True, "ALLOW", ""

    # 2. File Read / Edit / Write inspection
    if tool_name.lower() in {"read", "edit", "write", "multiedit", "read_file", "write_file", "edit_file"}:
        fpath = str(
            tool_input.get("file_path")
            or tool_input.get("path")
            or tool_input.get("target_file")
            or ""
        ).strip()
        for pat in SENSITIVE_FILE_PATTERNS:
            if pat.search(fpath):
                return (
                    False,
                    "SENSITIVE_FILE_GUARD",
                    f"Blocked {tool_name} on sensitive credential file `{fpath}`. Use `.env.example` or pass non-secret config instead.",
                )
        if strict_ci and tool_name.lower() in {"edit", "write", "multiedit", "write_file", "edit_file"}:
            if CI_WORKFLOW_PATTERN.search(fpath):
                return (
                    False,
                    "STRICT_CI_GUARD",
                    f"Blocked unconfirmed modification to CI workflow `{fpath}` (--strict-ci enabled).",
                )

    return True, "ALLOW", ""


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    strict_ci = "--strict-ci" in args or os.environ.get("CLAUDE_56_STRICT_CI") == "1"

    raw = sys.stdin.read().strip() if not sys.stdin.isatty() else ""
    if not raw:
        return 0
    try:
        event = json.loads(raw)
    except json.JSONDecodeError:
        return 0

    allowed, rule_id, reason = evaluate_tool_event(event, strict_ci=strict_ci)
    if not allowed:
        sys.stderr.write(f"[claude-5-6-toolkit safety-net:{rule_id}] {reason}\n")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
