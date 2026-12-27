"""Claude 5.6 (Opus 5.6 / Sonnet 5.6) breaking-change scanner, payload auto-migrator, and local doctor.

Detects all major breaking changes introduced in Anthropic's December 2026 Claude 5.6 release:
1. Legacy model IDs (claude-opus-5-5, claude-sonnet-5-5, claude-4.x, etc.)
2. `thinking: {"type": "enabled", "budget_tokens": ...}` -> HTTP 400 on 5.6
3. `thinking: {"type": "disabled"}` -> HTTP 400 on 5.6 (use output_config.effort="low")
4. `temperature` / `top_p` / `top_k` sampling params -> HTTP 400 on 5.6
5. `between_tools` parameter (removed in Sonnet 5.6) -> HTTP 400
6. `nullable: true` inside strict tool/structured-output JSON schemas -> HTTP 400
7. Mid-session dynamic `effort` switching -> invalidates 5.6 prompt cache prefix
8. Claude Code CLI version < 2.1.354 -> HTTP 403 version gate on 5.6 endpoints
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

MIN_CLAUDE_CODE_VERSION = (2, 1, 354)
RECOMMENDED_CLAUDE_CODE_VERSION = "2.1.358"
RECOMMENDED_DESKTOP_VERSION = "20.3155.1"

SCAN_EXTENSIONS = {
    ".py",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".jsx",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".sh",
    ".ps1",
}

SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".next",
    ".pytest_cache",
}


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str  # "error" (causes 400/403) | "warning" (cost/migration)
    file: str
    line: int
    summary: str
    fix: str
    snippet: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_semver(version_str: str) -> tuple[int, int, int] | None:
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", version_str or "")
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def map_budget_to_effort(budget_tokens: Any) -> str:
    """Map legacy thinking.budget_tokens integer to Claude 5.6 adaptive effort tier."""
    try:
        budget = int(budget_tokens)
    except (TypeError, ValueError):
        return "medium"
    if budget <= 2048:
        return "low"
    if budget <= 8192:
        return "medium"
    if budget <= 24576:
        return "high"
    return "max"


def upgrade_model_id(model_id: str) -> str:
    """Map legacy Claude Opus/Sonnet model identifiers to their 5.6 equivalents."""
    m = model_id.strip()
    lower = m.lower()
    if re.search(r"claude[-_.]?(opus)[-_.]?(3|4|5[-_.]5)", lower) or re.search(
        r"claude[-_.]?(3|4|5)[-_.]?\d*[-_.]?opus", lower
    ):
        return "claude-opus-5-6"
    if re.search(r"claude[-_.]?(sonnet)[-_.]?(3|4|5[-_.]5)", lower) or re.search(
        r"claude[-_.]?(3|4|5)[-_.]?\d*[-_.]?sonnet", lower
    ):
        return "claude-sonnet-5-6"
    return m


def _fix_nullable_schemas(obj: Any, findings: list[Finding], path: str = "$") -> Any:
    """Recursively replace JSON Schema `nullable: true` with JSON Schema union types."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        nullable_flag = obj.get("nullable") is True
        if nullable_flag:
            findings.append(
                Finding(
                    code="STRICT_SCHEMA_NULLABLE",
                    severity="error",
                    file=path,
                    line=1,
                    summary="JSON Schema `nullable: true` triggers HTTP 400 in Claude 5.6 strict tool/structured outputs.",
                    fix='Remove `"nullable": true` and convert `"type": "string"` to `"type": ["string", "null"]`.',
                    snippet='"nullable": true',
                )
            )
        for k, v in obj.items():
            if k == "nullable" and nullable_flag:
                continue
            out[k] = _fix_nullable_schemas(v, findings, f"{path}.{k}")
        if nullable_flag and "type" in out:
            cur_type = out["type"]
            if isinstance(cur_type, str) and cur_type != "null":
                out["type"] = [cur_type, "null"]
            elif isinstance(cur_type, list) and "null" not in cur_type:
                out["type"] = [*cur_type, "null"]
        return out
    if isinstance(obj, list):
        return [_fix_nullable_schemas(item, findings, f"{path}[{i}]") for i, item in enumerate(obj)]
    return obj


def migrate_payload(payload: dict[str, Any], target_model: str | None = None) -> tuple[dict[str, Any], list[Finding]]:
    """Inspect and auto-migrate an Anthropic Messages API JSON payload for Claude 5.6.

    Returns (migrated_payload, findings).
    """
    findings: list[Finding] = []
    migrated = copy.deepcopy(payload)

    model = str(migrated.get("model", ""))
    upgraded_model = target_model or upgrade_model_id(model)
    if model and upgraded_model != model:
        findings.append(
            Finding(
                code="OLD_MODEL_ID",
                severity="warning",
                file="payload.model",
                line=1,
                summary=f"Legacy model `{model}` can be upgraded to `{upgraded_model}` (same input/output price, 95% cache-read discount, 512-token cache min).",
                fix=f'Set `"model": "{upgraded_model}"`.',
                snippet=f'"model": "{model}"',
            )
        )
        migrated["model"] = upgraded_model
    elif target_model and not model:
        migrated["model"] = target_model

    # 1. Thinking block migration
    thinking = migrated.get("thinking")
    if isinstance(thinking, dict):
        t_type = str(thinking.get("type", "")).lower()
        if t_type == "enabled":
            budget = thinking.get("budget_tokens")
            effort = map_budget_to_effort(budget)
            findings.append(
                Finding(
                    code="LEGACY_THINKING_ENABLED",
                    severity="error",
                    file="payload.thinking",
                    line=1,
                    summary='`thinking: {"type": "enabled", "budget_tokens": ...}` returns HTTP 400 on Claude 5.6.',
                    fix=f'Replace with `"thinking": {{"type": "adaptive"}}` and `"output_config": {{"effort": "{effort}"}}`.',
                    snippet=json.dumps(thinking, ensure_ascii=False),
                )
            )
            migrated["thinking"] = {"type": "adaptive"}
            out_cfg = migrated.get("output_config")
            if not isinstance(out_cfg, dict):
                out_cfg = {}
            out_cfg.setdefault("effort", effort)
            migrated["output_config"] = out_cfg
        elif t_type == "disabled":
            findings.append(
                Finding(
                    code="LEGACY_THINKING_DISABLED",
                    severity="error",
                    file="payload.thinking",
                    line=1,
                    summary='`thinking: {"type": "disabled"}` returns HTTP 400 on Claude 5.6 (thinking is always on).',
                    fix='Remove `thinking` (or use `"type": "adaptive"`) and set `"output_config": {"effort": "low"}`.',
                    snippet=json.dumps(thinking, ensure_ascii=False),
                )
            )
            migrated.pop("thinking", None)
            out_cfg = migrated.get("output_config")
            if not isinstance(out_cfg, dict):
                out_cfg = {}
            out_cfg.setdefault("effort", "low")
            migrated["output_config"] = out_cfg

        if "between_tools" in thinking:
            findings.append(
                Finding(
                    code="LEGACY_BETWEEN_TOOLS",
                    severity="error",
                    file="payload.thinking.between_tools",
                    line=1,
                    summary="`between_tools` was removed in Claude Sonnet 5.6 and causes HTTP 400.",
                    fix="Remove `between_tools` and control reasoning depth with `output_config.effort`.",
                    snippet='"between_tools"',
                )
            )
            if isinstance(migrated.get("thinking"), dict):
                migrated["thinking"].pop("between_tools", None)

    if "between_tools" in migrated:
        findings.append(
            Finding(
                code="LEGACY_BETWEEN_TOOLS",
                severity="error",
                file="payload.between_tools",
                line=1,
                summary="`between_tools` was removed in Claude 5.6 and causes HTTP 400.",
                fix="Remove top-level `between_tools`.",
                snippet='"between_tools"',
            )
        )
        migrated.pop("between_tools", None)

    # 2. Sampling parameter conflicts
    for param in ("temperature", "top_p", "top_k"):
        if param in migrated and migrated[param] is not None:
            findings.append(
                Finding(
                    code="SAMPLING_PARAM_CONFLICT",
                    severity="error",
                    file=f"payload.{param}",
                    line=1,
                    summary=f"`{param}` is incompatible with Claude 5.6 always-on adaptive thinking and returns HTTP 400.",
                    fix=f"Remove `{param}` from Claude 5.6 requests.",
                    snippet=f'"{param}": {json.dumps(migrated[param])}',
                )
            )
            migrated.pop(param, None)

    # 3. Strict JSON schema `nullable: true` inside tools or output_config
    for field in ("tools", "output_config"):
        if field in migrated:
            migrated[field] = _fix_nullable_schemas(migrated[field], findings, f"payload.{field}")

    return migrated, findings


# Regex rules for static codebase scanning
_PATTERNS: list[tuple[str, str, re.Pattern[str], str, str]] = [
    (
        "LEGACY_THINKING_ENABLED",
        "error",
        re.compile(r"""["']?budget_tokens["']?\s*[:=]"""),
        "Manual `budget_tokens` in `thinking` triggers HTTP 400 on Claude 5.6.",
        'Migrate to `thinking: {"type": "adaptive"}` + `output_config: {"effort": "medium"}`.',
    ),
    (
        "LEGACY_THINKING_DISABLED",
        "error",
        re.compile(r"""thinking["']?\s*[:=]\s*\{[^}]*["']type["']\s*:\s*["']disabled["']"""),
        '`thinking: {"type": "disabled"}` triggers HTTP 400 on Claude 5.6.',
        'Drop `thinking.disabled` and set `output_config: {"effort": "low"}`.',
    ),
    (
        "LEGACY_BETWEEN_TOOLS",
        "error",
        re.compile(r"""["']?between_tools["']?\s*[:=]"""),
        "`between_tools` was removed in Sonnet 5.6 and causes HTTP 400.",
        "Remove `between_tools` and keep a consistent `output_config.effort`.",
    ),
    (
        "SAMPLING_PARAM_CONFLICT",
        "warning",
        re.compile(r"""["']?(?:temperature|top_p|top_k)["']?\s*[:=]\s*(?:0?\.\d+|1(?:\.0)?|\d+)"""),
        "Sampling parameter (`temperature`/`top_p`/`top_k`) causes HTTP 400 when sent to Claude 5.6.",
        "Strip sampling parameters whenever targeting `claude-opus-5-6` or `claude-sonnet-5-6`.",
    ),
    (
        "STRICT_SCHEMA_NULLABLE",
        "error",
        re.compile(r"""["']nullable["']\s*:\s*(?:true|True)"""),
        '`"nullable": true` in tool/structured-output JSON schema triggers HTTP 400 on Claude 5.6.',
        'Replace with standard JSON Schema array type, e.g. `"type": ["string", "null"]`.',
    ),
    (
        "OLD_MODEL_ID",
        "warning",
        re.compile(r"""claude-(?:opus|sonnet)-(?:5-5|4-\d+|3-\d+)"""),
        "Legacy Claude model identifier detected.",
        "Upgrade to `claude-opus-5-6` or `claude-sonnet-5-6` (same list price, 95% cache-read discount, 512-token cache min).",
    ),
]


def scan_text(content: str, filename: str = "<stdin>") -> list[Finding]:
    """Scan source code or config text for Claude 5.6 compatibility issues."""
    findings: list[Finding] = []
    lines = content.splitlines()
    mentions_claude = bool(
        re.search(r"claude|anthropic|messages\.create|/v1/messages", content, re.IGNORECASE)
    )

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "//")):
            continue
        for code, severity, pattern, summary, fix in _PATTERNS:
            if code == "SAMPLING_PARAM_CONFLICT" and not mentions_claude:
                continue
            if pattern.search(line):
                findings.append(
                    Finding(
                        code=code,
                        severity=severity,
                        file=filename,
                        line=idx,
                        summary=summary,
                        fix=fix,
                        snippet=stripped[:140],
                    )
                )

    # Check for dynamic effort mutation pattern (busts 5.6 prompt cache!)
    if re.search(r"output_config.*effort|effort\s*[:=]", content) and re.search(
        r"if\s+.*effort|effort\s*=\s*['\"](?:low|medium|high|max)['\"].*\n.*effort\s*=",
        content,
        re.DOTALL,
    ):
        findings.append(
            Finding(
                code="EFFORT_CACHE_BUST",
                severity="warning",
                file=filename,
                line=1,
                summary="Dynamic per-turn `output_config.effort` changes detected — changing effort mid-session invalidates the entire Claude 5.6 prompt cache.",
                fix="Pin one `output_config.effort` value per session/workload to preserve 95% cache-read hits.",
                snippet="dynamic output_config.effort",
            )
        )

    return findings


def scan_path(target: str | Path) -> list[Finding]:
    """Recursively scan a file or directory for Claude 5.6 breaking changes."""
    root = Path(target)
    if not root.exists():
        raise FileNotFoundError(f"Path not found: {root}")

    if root.is_file():
        return scan_text(root.read_text(encoding="utf-8", errors="ignore"), str(root))

    all_findings: list[Finding] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            if fpath.suffix.lower() not in SCAN_EXTENSIONS:
                continue
            try:
                if fpath.stat().st_size > 1_000_000:
                    continue
                text = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            rel = str(fpath.relative_to(root))
            all_findings.extend(scan_text(text, rel))
    return all_findings


def run_doctor() -> dict[str, Any]:
    """Read-only environment diagnostics for Claude 5.6 & Claude Code 2.1.354+ readiness."""
    checks: list[dict[str, Any]] = []

    # 1. Check `claude` CLI binary and version gate
    claude_bin = shutil.which("claude")
    cli_version_raw = ""
    cli_semver: tuple[int, int, int] | None = None
    if claude_bin:
        try:
            proc = subprocess.run(
                [claude_bin, "--version"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            cli_version_raw = (proc.stdout or proc.stderr or "").strip()
            cli_semver = parse_semver(cli_version_raw)
        except OSError:
            cli_version_raw = ""

    if not claude_bin:
        checks.append(
            {
                "name": "claude_cli",
                "status": "warn",
                "detail": "Claude Code CLI not found on PATH.",
                "advice": f"Install or update Claude Code >= {'.'.join(map(str, MIN_CLAUDE_CODE_VERSION))} (recommended {RECOMMENDED_CLAUDE_CODE_VERSION}) for Claude 5.6.",
            }
        )
    elif cli_semver and cli_semver < MIN_CLAUDE_CODE_VERSION:
        checks.append(
            {
                "name": "claude_cli",
                "status": "fail",
                "detail": f"Detected {cli_version_raw} (< 2.1.354). Claude 5.6 endpoints return HTTP 403 below 2.1.354.",
                "advice": f"Upgrade Claude Code to {RECOMMENDED_CLAUDE_CODE_VERSION}+ (or Desktop {RECOMMENDED_DESKTOP_VERSION}).",
            }
        )
    else:
        checks.append(
            {
                "name": "claude_cli",
                "status": "pass",
                "detail": f"Found {cli_version_raw or claude_bin} (meets >= 2.1.354 gate).",
                "advice": "Ready for Claude Opus 5.6 & Sonnet 5.6.",
            }
        )

    # 2. Check ~/.claude/settings.json for statusLine & PreToolUse hooks
    settings_path = Path.home() / ".claude" / "settings.json"
    if settings_path.exists():
        try:
            cfg = json.loads(settings_path.read_text(encoding="utf-8", errors="ignore"))
            has_statusline = bool(cfg.get("statusLine"))
            hooks = cfg.get("hooks") if isinstance(cfg.get("hooks"), dict) else {}
            has_pre_hook = bool(hooks.get("PreToolUse"))
            checks.append(
                {
                    "name": "claude_settings",
                    "status": "pass",
                    "detail": f"{settings_path} loaded (statusLine={'on' if has_statusline else 'off'}, PreToolUse={'on' if has_pre_hook else 'off'}).",
                    "advice": "Run `python3 src/cli.py setup --dry-run` to preview adding the 5.6 statusline & safety-net hook.",
                }
            )
        except json.JSONDecodeError as exc:
            checks.append(
                {
                    "name": "claude_settings",
                    "status": "fail",
                    "detail": f"{settings_path} contains invalid JSON: {exc}",
                    "advice": "Fix JSON syntax before running Claude Code.",
                }
            )
    else:
        checks.append(
            {
                "name": "claude_settings",
                "status": "info",
                "detail": f"{settings_path} does not exist yet.",
                "advice": "Run `python3 src/cli.py setup --apply` to initialize statusLine + PreToolUse safety hook.",
            }
        )

    # 3. Check ANTHROPIC_BASE_URL / proxy awareness (never reads or prints secret keys)
    base_url = os.environ.get("ANTHROPIC_BASE_URL", "")
    has_api_key = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
    checks.append(
        {
            "name": "api_endpoint",
            "status": "info",
            "detail": f"ANTHROPIC_BASE_URL={'(default official)' if not base_url else base_url}; auth_env={'set' if has_api_key else 'not set'}.",
            "advice": "Verify your endpoint passes through native 512-token Prompt Caching and returns 5m TTL cache hits (not 1h fallback).",
        }
    )

    overall = "fail" if any(c["status"] == "fail" for c in checks) else "ok"
    return {
        "overall": overall,
        "recommended_claude_code": RECOMMENDED_CLAUDE_CODE_VERSION,
        "recommended_claude_desktop": RECOMMENDED_DESKTOP_VERSION,
        "checks": checks,
    }
