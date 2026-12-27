"""Zero-dependency local Claude Code JSONL session cost & Prompt Caching auditor.

Reads local `~/.claude/projects/**/*.jsonl` transcript files (or any user-supplied
file/directory) 100% offline, extracts per-turn `usage` token tuples, computes exact
integer micro-USD spend (Official & 50% PAYG reference), and flags cache-efficiency
anomalies (low cache-read hit ratio or excessive cache-creation rewrites).
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    from .cost_engine import calculate_turn_cost_micro, format_usd
except ImportError:
    from cost_engine import calculate_turn_cost_micro, format_usd


def default_claude_projects_dir() -> Path:
    env_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    if env_dir:
        return Path(env_dir).expanduser() / "projects"
    return Path.home() / ".claude" / "projects"


def _extract_usage_record(entry: dict[str, Any]) -> dict[str, Any] | None:
    """Extract normalized (model, timestamp, 4 token counts) from a Claude Code JSONL line."""
    if not isinstance(entry, dict):
        return None

    msg = entry.get("message")
    usage = None
    model = None

    if isinstance(msg, dict) and isinstance(msg.get("usage"), dict):
        usage = msg["usage"]
        model = msg.get("model") or entry.get("model")
    elif isinstance(entry.get("usage"), dict):
        usage = entry["usage"]
        model = entry.get("model")

    if not isinstance(usage, dict):
        return None

    in_tok = int(usage.get("input_tokens") or 0)
    out_tok = int(usage.get("output_tokens") or 0)
    cr_tok = int(usage.get("cache_read_input_tokens") or 0)
    cw_tok = int(usage.get("cache_creation_input_tokens") or 0)

    if in_tok + out_tok + cr_tok + cw_tok <= 0:
        return None

    ts = str(entry.get("timestamp") or "")
    req_id = str(entry.get("requestId") or (msg.get("id") if isinstance(msg, dict) else "") or "")
    return {
        "request_id": req_id,
        "model": str(model or "claude-sonnet-5-6"),
        "timestamp": ts,
        "input_tokens": max(0, in_tok),
        "output_tokens": max(0, out_tok),
        "cache_read_tokens": max(0, cr_tok),
        "cache_write_tokens": max(0, cw_tok),
    }


def _parse_iso_day(ts: str) -> tuple[str, datetime | None]:
    if not ts:
        return "unknown", None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%d"), dt
    except ValueError:
        return ts[:10] if len(ts) >= 10 else "unknown", None


def audit_jsonl_paths(
    target: str | Path | None = None,
    *,
    days: int | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Audit one JSONL file or recursively scan a Claude Code projects directory."""
    root = Path(target).expanduser() if target else default_claude_projects_dir()
    if not root.exists():
        return {
            "root": str(root),
            "exists": False,
            "files_scanned": 0,
            "turns": 0,
            "totals": {},
            "by_model": {},
            "by_day": {},
            "warnings": [f"Directory or file not found: {root}"],
        }

    files = [root] if root.is_file() else sorted(root.rglob("*.jsonl"))
    cutoff: datetime | None = None
    if days is not None and days > 0:
        ref_now = now_utc or datetime.now(timezone.utc)
        cutoff = ref_now - timedelta(days=days)

    seen_req_ids: set[str] = set()
    turns = 0
    total_in = total_out = total_cr = total_cw = 0
    total_official_micro = 0
    total_payg50_micro = 0
    by_model: dict[str, dict[str, int]] = {}
    by_day: dict[str, dict[str, int]] = {}

    for fpath in files:
        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for line in text.splitlines():
            s = line.strip()
            if not s or not s.startswith("{"):
                continue
            try:
                raw = json.loads(s)
            except json.JSONDecodeError:
                continue
            rec = _extract_usage_record(raw)
            if not rec:
                continue

            rid = rec["request_id"]
            if rid:
                if rid in seen_req_ids:
                    continue
                seen_req_ids.add(rid)

            day_str, dt = _parse_iso_day(rec["timestamp"])
            if cutoff is not None and dt is not None:
                dt_utc = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
                if dt_utc < cutoff:
                    continue

            bill = calculate_turn_cost_micro(
                rec["model"],
                input_tokens=rec["input_tokens"],
                output_tokens=rec["output_tokens"],
                cache_read_tokens=rec["cache_read_tokens"],
                cache_write_tokens=rec["cache_write_tokens"],
                discount_bps=5_000,
            )

            turns += 1
            total_in += rec["input_tokens"]
            total_out += rec["output_tokens"]
            total_cr += rec["cache_read_tokens"]
            total_cw += rec["cache_write_tokens"]
            total_official_micro += bill["official_total_micro"]
            total_payg50_micro += bill["discounted_total_micro"]

            m_bucket = by_model.setdefault(
                rec["model"],
                {"turns": 0, "input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "official_micro": 0, "payg50_micro": 0},
            )
            m_bucket["turns"] += 1
            m_bucket["input"] += rec["input_tokens"]
            m_bucket["output"] += rec["output_tokens"]
            m_bucket["cache_read"] += rec["cache_read_tokens"]
            m_bucket["cache_write"] += rec["cache_write_tokens"]
            m_bucket["official_micro"] += bill["official_total_micro"]
            m_bucket["payg50_micro"] += bill["discounted_total_micro"]

            d_bucket = by_day.setdefault(
                day_str,
                {"turns": 0, "official_micro": 0, "payg50_micro": 0, "cache_read": 0, "prompt_total": 0},
            )
            d_bucket["turns"] += 1
            d_bucket["official_micro"] += bill["official_total_micro"]
            d_bucket["payg50_micro"] += bill["discounted_total_micro"]
            d_bucket["cache_read"] += rec["cache_read_tokens"]
            d_bucket["prompt_total"] += rec["input_tokens"] + rec["cache_read_tokens"] + rec["cache_write_tokens"]

    prompt_total = total_in + total_cr + total_cw
    cache_hit_pct = round((total_cr / prompt_total) * 100, 1) if prompt_total > 0 else 0.0
    cache_write_ratio_pct = round((total_cw / prompt_total) * 100, 1) if prompt_total > 0 else 0.0

    warnings: list[str] = []
    if turns >= 5 and prompt_total > 10_000:
        if total_cr == 0:
            warnings.append(
                "Zero cache_read_input_tokens observed across 5+ turns — check if a proxy/relay is stripping cache_control or if session prefixes are < 512 tokens."
            )
        elif cache_hit_pct < 50.0:
            warnings.append(
                f"Low Prompt Caching hit ratio ({cache_hit_pct}%). Frequent mid-session effort switches or >5m idle gaps may be busting your 5.6 cache."
            )
        if turns >= 8 and cache_write_ratio_pct > 35.0:
            warnings.append(
                f"High cache-write share ({cache_write_ratio_pct}% of prompt tokens). Pin a single output_config.effort tier per session to avoid repeated rewrites."
            )

    return {
        "root": str(root),
        "exists": True,
        "files_scanned": len(files),
        "turns": turns,
        "totals": {
            "input_tokens": total_in,
            "output_tokens": total_out,
            "cache_read_tokens": total_cr,
            "cache_write_tokens": total_cw,
            "prompt_total_tokens": prompt_total,
            "cache_hit_pct": cache_hit_pct,
            "cache_write_ratio_pct": cache_write_ratio_pct,
            "official_micro_usd": total_official_micro,
            "official_usd": format_usd(total_official_micro),
            "payg50_micro_usd": total_payg50_micro,
            "payg50_usd": format_usd(total_payg50_micro),
        },
        "by_model": by_model,
        "by_day": by_day,
        "warnings": warnings,
    }
