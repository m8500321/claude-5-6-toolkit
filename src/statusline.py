"""Claude Code 5.6 Statusline renderer (zero external dependencies).

Inspired by ccstatusline and claude-code-usage-bar, tailored for Claude 5.6:
- Model & adaptive effort badge (Opus 5.6 / Sonnet 5.6 / Fable 5.2)
- 1M / 200K context window progress bar with threshold colors
- 512-token Prompt Caching hit ratio & 5-minute TTL countdown
- Exact micro-USD session cost (with optional 50% PAYG reference)
- Git branch & worktree indicator + session +/− diff stats
- 3 built-in themes: aurora, minimal, powerline
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

try:
    from .cost_engine import MIN_CACHE_TOKENS_56, calculate_turn_cost_micro, format_usd, resolve_rate
except ImportError:
    from cost_engine import MIN_CACHE_TOKENS_56, calculate_turn_cost_micro, format_usd, resolve_rate


# ANSI escape helpers
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"

THEMES: dict[str, dict[str, str]] = {
    "aurora": {
        "model": "\033[38;5;111m",
        "effort": "\033[38;5;183m",
        "ok": "\033[38;5;78m",
        "warn": "\033[38;5;215m",
        "danger": "\033[38;5;203m",
        "cache": "\033[38;5;81m",
        "cost": "\033[38;5;222m",
        "git": "\033[38;5;147m",
        "sep": "\033[38;5;240m",
    },
    "minimal": {
        "model": "\033[1m",
        "effort": "\033[2m",
        "ok": "\033[32m",
        "warn": "\033[33m",
        "danger": "\033[31m",
        "cache": "\033[36m",
        "cost": "\033[33m",
        "git": "\033[35m",
        "sep": "\033[90m",
    },
    "powerline": {
        "model": "\033[1;38;5;39m",
        "effort": "\033[38;5;213m",
        "ok": "\033[38;5;84m",
        "warn": "\033[38;5;220m",
        "danger": "\033[1;38;5;196m",
        "cache": "\033[38;5;51m",
        "cost": "\033[38;5;228m",
        "git": "\033[38;5;141m",
        "sep": "\033[38;5;244m",
    },
}

CACHE_STATE_FILE = Path.home() / ".claude" / ".claude-56-cache-ts.json"


def _paint(text: str, code: str, use_color: bool) -> str:
    return f"{code}{text}{RESET}" if use_color else text


def _short_model_name(model_id: str, display_name: str = "") -> str:
    raw = (display_name or model_id or "Claude 5.6").strip()
    lower = (model_id or raw).lower()
    if "opus-5-6" in lower or "opus 5.6" in lower:
        return "Opus 5.6"
    if "sonnet-5-6" in lower or "sonnet 5.6" in lower:
        return "Sonnet 5.6"
    if "opus-5-5" in lower or "opus 5.5" in lower:
        return "Opus 5.5"
    if "sonnet-5-5" in lower or "sonnet 5.5" in lower:
        return "Sonnet 5.5"
    if "fable" in lower:
        return "Fable 5.2"
    return raw[:20]


def _render_bar(pct: float, width: int = 8) -> str:
    clamped = max(0.0, min(100.0, pct))
    filled = int(round((clamped / 100.0) * width))
    return "█" * filled + "░" * (width - filled)


def _format_ttl_remaining(remaining_sec: int) -> str:
    if remaining_sec <= 0:
        return "expired"
    mins, secs = divmod(remaining_sec, 60)
    return f"{mins}m{secs:02d}s"


def _update_cache_ttl(session_id: str, cache_tokens: int, now_ts: float | None = None, state_file: Path | None = None) -> int:
    """Track 5-minute prompt-cache TTL countdown across statusline invocations."""
    now = now_ts if now_ts is not None else time.time()
    path = state_file or CACHE_STATE_FILE
    state: dict[str, Any] = {}
    try:
        if path.exists():
            state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        state = {}

    entry = state.get(session_id, {})
    last_tokens = int(entry.get("tokens", 0))
    last_ts = float(entry.get("ts", 0.0))

    if cache_tokens > 0 and (cache_tokens != last_tokens or last_ts <= 0):
        last_ts = now
        state[session_id] = {"tokens": cache_tokens, "ts": last_ts}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(state), encoding="utf-8")
        except OSError:
            pass

    if last_ts <= 0 or cache_tokens <= 0:
        return 0
    elapsed = int(now - last_ts)
    return max(0, 300 - elapsed)


def _detect_git_branch(cwd: str) -> str:
    if not cwd or not Path(cwd).exists():
        return ""
    try:
        proc = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    return ""


def render_statusline(
    payload: dict[str, Any],
    *,
    theme: str = "aurora",
    use_color: bool = True,
    show_payg: bool = False,
    now_ts: float | None = None,
    state_file: Path | None = None,
) -> str:
    """Render a compact 1-line Claude 5.6 statusline from Claude Code's stdin JSON."""
    palette = THEMES.get(theme, THEMES["aurora"])
    sep = _paint(" │ " if theme != "powerline" else "  ", palette["sep"], use_color)

    model_obj = payload.get("model") or {}
    model_id = str(model_obj.get("id") or payload.get("model_id") or "claude-sonnet-5-6")
    display_name = str(model_obj.get("display_name") or "")
    short_model = _short_model_name(model_id, display_name)
    rate = resolve_rate(model_id)

    effort = str(
        payload.get("effort")
        or (payload.get("output_config") or {}).get("effort")
        or os.environ.get("CLAUDE_EFFORT")
        or "medium"
    ).lower()

    # Context window calculations
    cw = payload.get("context_window") or {}
    cur = cw.get("current_usage") or {}
    ctx_size = int(cw.get("context_window_size") or rate.context_window or 1_000_000)

    in_tok = int(cur.get("input_tokens") or 0)
    out_tok = int(cur.get("output_tokens") or 0)
    cr_tok = int(cur.get("cache_read_input_tokens") or 0)
    cw_tok = int(cur.get("cache_creation_input_tokens") or 0)

    total_ctx_tokens = in_tok + cr_tok + cw_tok
    if cw.get("used_percentage") is not None:
        used_pct = float(cw["used_percentage"])
    else:
        used_pct = (total_ctx_tokens / ctx_size * 100.0) if ctx_size > 0 else 0.0

    pct_color = palette["ok"]
    if used_pct >= 80:
        pct_color = palette["danger"]
    elif used_pct >= 60:
        pct_color = palette["warn"]

    ctx_bar = _render_bar(used_pct, width=8)
    ctx_seg = _paint(f"{ctx_bar} {used_pct:.0f}%", pct_color, use_color)

    # Prompt caching hit ratio & 5m TTL countdown
    prompt_total = in_tok + cr_tok + cw_tok
    session_id = str(payload.get("session_id") or "default")
    if cr_tok > 0 and prompt_total > 0:
        hit_pct = int(round(cr_tok / prompt_total * 100))
        ttl_rem = _update_cache_ttl(session_id, cr_tok + cw_tok, now_ts=now_ts, state_file=state_file)
        cache_txt = f"❄ {hit_pct}% ({_format_ttl_remaining(ttl_rem)})"
        cache_seg = _paint(cache_txt, palette["cache"] if ttl_rem > 0 else palette["warn"], use_color)
    elif cw_tok > 0:
        ttl_rem = _update_cache_ttl(session_id, cw_tok, now_ts=now_ts, state_file=state_file)
        cache_seg = _paint(f"❄ primed ({_format_ttl_remaining(ttl_rem)})", palette["cache"], use_color)
    elif 0 < prompt_total < MIN_CACHE_TOKENS_56:
        cache_seg = _paint(f"❄ <{MIN_CACHE_TOKENS_56}t", palette["sep"], use_color)
    else:
        cache_seg = _paint("❄ cold", palette["sep"], use_color)

    # Cost segment (prefer Claude Code's reported total_cost_usd; else compute exact micro-USD)
    cost_obj = payload.get("cost") or {}
    if cost_obj.get("total_cost_usd") is not None:
        official_micro = int(round(float(cost_obj["total_cost_usd"]) * 1_000_000))
    else:
        official_micro = calculate_turn_cost_micro(
            model_id,
            input_tokens=int(cw.get("total_input_tokens") or in_tok),
            output_tokens=int(cw.get("total_output_tokens") or out_tok),
            cache_read_tokens=cr_tok,
            cache_write_tokens=cw_tok,
        )["official_total_micro"]

    cost_txt = format_usd(official_micro)
    if show_payg:
        payg_micro = (official_micro + 1) // 2
        cost_txt += f" (50%: {format_usd(payg_micro)})"
    cost_seg = _paint(cost_txt, palette["cost"], use_color)

    # Workspace & git branch
    ws = payload.get("workspace") or {}
    cwd = str(ws.get("current_dir") or ws.get("project_dir") or "")
    branch = str(payload.get("git_branch") or "") or _detect_git_branch(cwd)
    added = int(cost_obj.get("total_lines_added") or 0)
    removed = int(cost_obj.get("total_lines_removed") or 0)

    segments = [
        _paint(short_model, palette["model"], use_color)
        + " "
        + _paint(f"[{effort}]", palette["effort"], use_color),
        ctx_seg,
        cache_seg,
        cost_seg,
    ]
    if branch:
        git_txt = f"⎇ {branch}"
        if added or removed:
            git_txt += f" +{added}/-{removed}"
        segments.append(_paint(git_txt, palette["git"], use_color))

    return sep.join(segments)


DEMO_PAYLOAD: dict[str, Any] = {
    "session_id": "demo-56-session",
    "version": "2.1.358",
    "model": {"id": "claude-opus-5-6", "display_name": "Claude Opus 5.6"},
    "effort": "medium",
    "git_branch": "feat/claude-56-migration",
    "cost": {
        "total_cost_usd": 0.1482,
        "total_lines_added": 184,
        "total_lines_removed": 42,
    },
    "context_window": {
        "context_window_size": 1_000_000,
        "used_percentage": 28,
        "current_usage": {
            "input_tokens": 1_850,
            "output_tokens": 920,
            "cache_read_input_tokens": 26_400,
            "cache_creation_input_tokens": 0,
        },
    },
}


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    theme = os.environ.get("CLAUDE_56_THEME", "aurora")
    show_payg = "--show-payg" in args or os.environ.get("CLAUDE_56_SHOW_PAYG") == "1"
    use_color = "--no-color" not in args and os.environ.get("NO_COLOR") is None

    for i, a in enumerate(args):
        if a == "--theme" and i + 1 < len(args):
            theme = args[i + 1]

    if "--demo" in args:
        payload = DEMO_PAYLOAD
    else:
        raw = sys.stdin.read().strip() if not sys.stdin.isatty() else ""
        if not raw:
            payload = DEMO_PAYLOAD
        else:
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                payload = {}

    print(render_statusline(payload, theme=theme, use_color=use_color, show_payg=show_payg))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
