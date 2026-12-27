#!/usr/bin/env python3
"""Unified CLI for claude-5-6-toolkit.

Commands:
  scan <path>         Scan code/configs for Claude 5.6 breaking changes (HTTP 400 / cache-bust / legacy IDs)
  migrate <file.json> Auto-migrate an Anthropic Messages API JSON payload for Claude Opus/Sonnet 5.6
  roi                 Simulate 20-turn 512-token Prompt Caching & Adaptive Effort ROI (exact micro-USD)
  statusline          Render Claude Code 5.6 statusLine from stdin JSON (or --demo)
  doctor              Read-only local readiness check (Claude Code >= 2.1.354, settings.json, hooks)
  setup               Generate or safely merge statusLine + PreToolUse safety-net into ~/.claude/settings.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

try:
    from .cost_engine import format_usd, simulate_session_roi
    from .migrator import migrate_payload, run_doctor, scan_path
    from .session_auditor import audit_jsonl_paths
    from .statusline import DEMO_PAYLOAD, render_statusline
except ImportError:
    from cost_engine import format_usd, simulate_session_roi
    from migrator import migrate_payload, run_doctor, scan_path
    from session_auditor import audit_jsonl_paths
    from statusline import DEMO_PAYLOAD, render_statusline


def build_settings_snippet(repo_root: Path, theme: str = "aurora", strict_ci: bool = False) -> dict[str, Any]:
    """Build a portable Claude Code settings.json snippet for statusLine + PreToolUse hook."""
    statusline_script = (repo_root / "src" / "statusline.py").resolve()
    hook_script = (repo_root / "hooks" / "safety_net.py").resolve()
    strict_flag = " --strict-ci" if strict_ci else ""
    return {
        "statusLine": {
            "type": "command",
            "command": f'python3 "{statusline_script}" --theme {theme}',
        },
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Bash|Edit|Write|Read",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f'python3 "{hook_script}"{strict_flag}',
                        }
                    ],
                }
            ]
        },
    }


def merge_settings(existing: dict[str, Any], snippet: dict[str, Any]) -> dict[str, Any]:
    """Safely merge statusLine and PreToolUse hook without clobbering existing user hooks."""
    merged = json.loads(json.dumps(existing))
    merged["statusLine"] = snippet["statusLine"]

    hooks = merged.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}
    pre_list = hooks.get("PreToolUse")
    if not isinstance(pre_list, list):
        pre_list = []

    new_entry = snippet["hooks"]["PreToolUse"][0]
    new_cmd = new_entry["hooks"][0]["command"]
    already_present = any(
        isinstance(item, dict)
        and any(
            isinstance(h, dict) and "safety_net.py" in str(h.get("command", ""))
            for h in (item.get("hooks") or [])
        )
        for item in pre_list
    )
    if not already_present:
        pre_list.append(new_entry)
    else:
        for item in pre_list:
            if isinstance(item, dict):
                for h in item.get("hooks") or []:
                    if isinstance(h, dict) and "safety_net.py" in str(h.get("command", "")):
                        h["command"] = new_cmd

    hooks["PreToolUse"] = pre_list
    merged["hooks"] = hooks
    return merged


def cmd_scan(args: argparse.Namespace) -> int:
    findings = scan_path(args.target)
    if args.json:
        print(json.dumps({"count": len(findings), "findings": [f.to_dict() for f in findings]}, indent=2, ensure_ascii=False))
    else:
        if not findings:
            print(f"[OK] No Claude 5.6 breaking changes found in {args.target}")
            return 0
        print(f"Found {len(findings)} Claude 5.6 compatibility item(s) in {args.target}:\n")
        for f in findings:
            tag = "ERROR" if f.severity == "error" else "WARN "
            print(f"  [{tag}] {f.code} @ {f.file}:{f.line}")
            print(f"          {f.summary}")
            print(f"          Fix: {f.fix}")
    errors = [f for f in findings if f.severity == "error"]
    return 1 if (errors and not args.no_fail) else 0


def cmd_migrate(args: argparse.Namespace) -> int:
    raw = Path(args.file).read_text(encoding="utf-8") if args.file != "-" else sys.stdin.read()
    payload = json.loads(raw)
    migrated, findings = migrate_payload(payload, target_model=args.model)
    if args.output:
        Path(args.output).write_text(json.dumps(migrated, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.json:
        print(
            json.dumps(
                {
                    "findings": [f.to_dict() for f in findings],
                    "migrated_payload": migrated,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        print(f"=== Claude 5.6 Payload Auto-Migrator ({len(findings)} change(s)) ===")
        for f in findings:
            print(f"  - [{f.code}] {f.summary}")
            print(f"    -> {f.fix}")
        print("\n--- Migrated Claude 5.6 Payload ---")
        print(json.dumps(migrated, indent=2, ensure_ascii=False))
    return 0


def cmd_roi(args: argparse.Namespace) -> int:
    res = simulate_session_roi(
        model_id=args.model,
        turns=args.turns,
        prefix_tokens=args.prefix_tokens,
        new_input_per_turn=args.new_input,
        base_output_per_turn=args.output_tokens,
        effort=args.effort,
        effort_switches=args.effort_switches,
        ttl=args.ttl,
        sessions_per_month=args.sessions_per_month,
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    print(f"=== Claude 5.6 Cache & Effort ROI ({res['display_name']}, {res['turns']} turns, effort={res['effort']}, TTL={res['ttl']}) ===")
    print(f"  Cache eligible (>= {res['min_cache_tokens']} tokens): {'YES' if res['cache_eligible'] else 'NO (below 512-token threshold!)'}")
    print(f"  No-cache session cost (official):    {format_usd(res['no_cache_session_micro'])}")
    print(f"  5.6 cached session cost (official):  {format_usd(res['cached_steady_session_micro'])}  (saves {res['cache_savings_pct']}%)")
    if res["effort_switch_penalty_micro"] > 0:
        print(
            f"  Mid-session effort switch penalty:   +{format_usd(res['effort_switch_penalty_micro'])} "
            f"(total {format_usd(res['cached_with_switches_session_micro'])})"
        )
    print(f"  50% PAYG session reference:          {format_usd(res['payg_50_session_micro'])}")
    print(f"  Monthly ({res['sessions_per_month']} sessions): Official {format_usd(res['monthly_official_micro'])} | 50% PAYG {format_usd(res['monthly_payg_50_micro'])}")
    return 0


def cmd_statusline(args: argparse.Namespace) -> int:
    if args.demo or sys.stdin.isatty():
        payload = DEMO_PAYLOAD
    else:
        raw = sys.stdin.read().strip()
        payload = json.loads(raw) if raw else DEMO_PAYLOAD
    print(
        render_statusline(
            payload,
            theme=args.theme,
            use_color=not args.no_color,
            show_payg=args.show_payg,
        )
    )
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    report = run_doctor()
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print("=== Claude 5.6 Environment Doctor (Read-Only) ===")
        for chk in report["checks"]:
            print(f"  [{chk['status'].upper():4}] {chk['name']}: {chk['detail']}")
            print(f"         -> {chk['advice']}")
    return 1 if report["overall"] == "fail" else 0


def cmd_audit_sessions(args: argparse.Namespace) -> int:
    report = audit_jsonl_paths(args.path, days=args.days)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    if not report["exists"]:
        print(f"[INFO] {report['warnings'][0]}")
        print("Tip: pass a .jsonl file or directory, e.g. `python3 src/cli.py audit-sessions examples/sample-claude-session.jsonl`")
        return 0
    t = report["totals"]
    print(f"=== Claude Code Local Session & Cache Audit ({report['files_scanned']} file(s), {report['turns']} turn(s)) ===")
    print(f"  Source:             {report['root']}")
    print(f"  Prompt Cache Hit:   {t['cache_hit_pct']}%  (cache_read={t['cache_read_tokens']:,} / prompt_total={t['prompt_total_tokens']:,})")
    print(f"  Cache Write Share:  {t['cache_write_ratio_pct']}%  (cache_write={t['cache_write_tokens']:,})")
    print(f"  Official API Cost:  {t['official_usd']} ({t['official_micro_usd']:,} micro-USD)")
    print(f"  50% PAYG Reference: {t['payg50_usd']} ({t['payg50_micro_usd']:,} micro-USD)")
    if report["by_model"]:
        print("\n  Per-Model Breakdown:")
        for model, m in sorted(report["by_model"].items()):
            print(f"    - {model:<22} turns={m['turns']:<4} in={m['input']:<8,} cr={m['cache_read']:<9,} out={m['output']:<7,} official={format_usd(m['official_micro'])}")
    if report["warnings"]:
        print("\n  [!] Cache-Efficiency Warnings:")
        for w in report["warnings"]:
            print(f"    - {w}")
    return 0


def cmd_setup(args: argparse.Namespace) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    snippet = build_settings_snippet(repo_root, theme=args.theme, strict_ci=args.strict_ci)
    settings_path = Path(args.settings_path).expanduser() if args.settings_path else (Path.home() / ".claude" / "settings.json")

    existing: dict[str, Any] = {}
    if settings_path.exists():
        existing = json.loads(settings_path.read_text(encoding="utf-8"))
    merged = merge_settings(existing, snippet)

    if args.apply:
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"[OK] Updated {settings_path} with Claude 5.6 statusLine (theme={args.theme}) and PreToolUse safety-net hook.")
    else:
        print(f"# Dry-run preview for {settings_path} (pass --apply to write):")
        print(json.dumps(merged, indent=2, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="claude-56-toolkit",
        description="Claude Opus 5.6 & Sonnet 5.6 migration linter, statusline, PreToolUse safety-net, and exact cache ROI toolkit.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="Scan a file or directory for Claude 5.6 breaking changes")
    p_scan.add_argument("target", help="File or directory to scan")
    p_scan.add_argument("--json", action="store_true", help="Output JSON report")
    p_scan.add_argument("--no-fail", action="store_true", help="Always exit 0 even if errors are found")
    p_scan.set_defaults(func=cmd_scan)

    p_mig = sub.add_parser("migrate", help="Auto-migrate an Anthropic Messages JSON payload to Claude 5.6")
    p_mig.add_argument("file", help="Path to JSON payload (or '-' for stdin)")
    p_mig.add_argument("--model", default=None, help="Target model ID (e.g. claude-opus-5-6 or claude-sonnet-5-6)")
    p_mig.add_argument("-o", "--output", default=None, help="Write migrated JSON to file")
    p_mig.add_argument("--json", action="store_true", help="Output JSON result")
    p_mig.set_defaults(func=cmd_migrate)

    p_roi = sub.add_parser("roi", help="Simulate Claude 5.6 512-token cache & effort ROI in exact micro-USD")
    p_roi.add_argument("--model", default="claude-opus-5-6")
    p_roi.add_argument("--turns", type=int, default=20)
    p_roi.add_argument("--prefix-tokens", type=int, default=24000)
    p_roi.add_argument("--new-input", type=int, default=1200)
    p_roi.add_argument("--output-tokens", type=int, default=900)
    p_roi.add_argument("--effort", choices=["low", "medium", "high", "max"], default="medium")
    p_roi.add_argument("--effort-switches", type=int, default=0)
    p_roi.add_argument("--ttl", choices=["5m", "1h"], default="5m")
    p_roi.add_argument("--sessions-per-month", type=int, default=30)
    p_roi.add_argument("--json", action="store_true")
    p_roi.set_defaults(func=cmd_roi)

    p_sl = sub.add_parser("statusline", help="Render Claude Code 5.6 statusLine")
    p_sl.add_argument("--theme", choices=["aurora", "minimal", "powerline"], default="aurora")
    p_sl.add_argument("--demo", action="store_true")
    p_sl.add_argument("--no-color", action="store_true")
    p_sl.add_argument("--show-payg", action="store_true")
    p_sl.set_defaults(func=cmd_statusline)

    p_doc = sub.add_parser("doctor", help="Read-only Claude 5.6 & Claude Code 2.1.354+ readiness check")
    p_doc.add_argument("--json", action="store_true")
    p_doc.set_defaults(func=cmd_doctor)

    p_aud = sub.add_parser("audit-sessions", help="Audit local ~/.claude/projects/**/*.jsonl logs for exact cost & cache-hit ratio")
    p_aud.add_argument("path", nargs="?", default=None, help="Optional .jsonl file or directory (defaults to ~/.claude/projects)")
    p_aud.add_argument("--days", type=int, default=None, help="Only include turns from the last N days")
    p_aud.add_argument("--json", action="store_true")
    p_aud.set_defaults(func=cmd_audit_sessions)

    p_set = sub.add_parser("setup", help="Preview or apply statusLine & safety-net hook to ~/.claude/settings.json")
    p_set.add_argument("--theme", choices=["aurora", "minimal", "powerline"], default="aurora")
    p_set.add_argument("--strict-ci", action="store_true")
    p_set.add_argument("--settings-path", default=None)
    p_set.add_argument("--apply", action="store_true", help="Write merged settings to disk (default is dry-run)")
    p_set.set_defaults(func=cmd_setup)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
