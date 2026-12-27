"""Claude 5.6 (Opus 5.6 / Sonnet 5.6) exact integer micro-USD pricing & 512-token cache ROI engine.

All monetary amounts use exact integer micro-USD (1 USD = 1_000_000 micro-USD)
to eliminate floating-point rounding drift in billing reconciliation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

MICRO_PER_USD = 1_000_000
TOKENS_PER_MILLION = 1_000_000

# Minimum prefix tokens required to trigger Prompt Caching on Claude 5.6.
MIN_CACHE_TOKENS_56 = 512


@dataclass(frozen=True)
class ModelRate:
    """Per-1M-token rates expressed as exact integer micro-USD."""

    model_id: str
    display_name: str
    family: str
    input_per_mtok: int
    output_per_mtok: int
    cache_read_per_mtok: int
    cache_write_5m_per_mtok: int
    cache_write_1h_per_mtok: int
    min_cache_tokens: int
    context_window: int
    max_output_tokens: int
    adaptive_thinking_only: bool


# Official Anthropic API rates as of December 2026 (in exact micro-USD per 1M tokens).
OFFICIAL_RATES: dict[str, ModelRate] = {
    "claude-opus-5-6": ModelRate(
        model_id="claude-opus-5-6",
        display_name="Claude Opus 5.6",
        family="opus",
        input_per_mtok=4_000_000,          # $4.00 / 1M
        output_per_mtok=20_000_000,        # $20.00 / 1M
        cache_read_per_mtok=200_000,       # $0.20 / 1M (95% discount!)
        cache_write_5m_per_mtok=5_000_000, # $5.00 / 1M (1.25x)
        cache_write_1h_per_mtok=8_000_000, # $8.00 / 1M (2.0x)
        min_cache_tokens=512,
        context_window=1_000_000,
        max_output_tokens=128_000,
        adaptive_thinking_only=True,
    ),
    "claude-sonnet-5-6": ModelRate(
        model_id="claude-sonnet-5-6",
        display_name="Claude Sonnet 5.6",
        family="sonnet",
        input_per_mtok=2_000_000,          # $2.00 / 1M
        output_per_mtok=10_000_000,        # $10.00 / 1M
        cache_read_per_mtok=100_000,       # $0.10 / 1M (95% discount!)
        cache_write_5m_per_mtok=2_500_000, # $2.50 / 1M (1.25x)
        cache_write_1h_per_mtok=4_000_000, # $4.00 / 1M (2.0x)
        min_cache_tokens=512,
        context_window=1_000_000,
        max_output_tokens=128_000,
        adaptive_thinking_only=True,
    ),
    "claude-opus-5-5": ModelRate(
        model_id="claude-opus-5-5",
        display_name="Claude Opus 5.5 (Legacy)",
        family="opus",
        input_per_mtok=4_000_000,
        output_per_mtok=20_000_000,
        cache_read_per_mtok=400_000,       # $0.40 / 1M (90% discount)
        cache_write_5m_per_mtok=5_000_000,
        cache_write_1h_per_mtok=8_000_000,
        min_cache_tokens=1024,
        context_window=200_000,
        max_output_tokens=64_000,
        adaptive_thinking_only=False,
    ),
    "claude-sonnet-5-5": ModelRate(
        model_id="claude-sonnet-5-5",
        display_name="Claude Sonnet 5.5 (Legacy)",
        family="sonnet",
        input_per_mtok=2_000_000,
        output_per_mtok=10_000_000,
        cache_read_per_mtok=200_000,       # $0.20 / 1M (90% discount)
        cache_write_5m_per_mtok=2_500_000,
        cache_write_1h_per_mtok=4_000_000,
        min_cache_tokens=1024,
        context_window=200_000,
        max_output_tokens=64_000,
        adaptive_thinking_only=False,
    ),
    "claude-fable-5-2": ModelRate(
        model_id="claude-fable-5-2",
        display_name="Claude Fable 5.2",
        family="fable",
        input_per_mtok=1_000_000,
        output_per_mtok=5_000_000,
        cache_read_per_mtok=100_000,
        cache_write_5m_per_mtok=1_250_000,
        cache_write_1h_per_mtok=2_000_000,
        min_cache_tokens=1024,
        context_window=200_000,
        max_output_tokens=64_000,
        adaptive_thinking_only=False,
    ),
}

# Typical adaptive-thinking output token multipliers by effort tier.
EFFORT_MULTIPLIERS: dict[str, tuple[int, int]] = {
    # numerator, denominator (exact rational)
    "low": (10, 10),     # 1.0x — effectively minimal thinking
    "medium": (14, 10),  # 1.4x — Claude Code default
    "high": (21, 10),    # 2.1x — deep multi-file planning
    "max": (32, 10),     # 3.2x — long-horizon audit / architecture
}


def _mul_div_round(tokens: int, rate_per_mtok: int) -> int:
    """Compute round(tokens * rate_per_mtok / 1_000_000) using exact integer math."""
    if tokens <= 0 or rate_per_mtok <= 0:
        return 0
    return (tokens * rate_per_mtok + TOKENS_PER_MILLION // 2) // TOKENS_PER_MILLION


def format_usd(micro_usd: int) -> str:
    """Format exact integer micro-USD as human-readable USD string."""
    sign = "-" if micro_usd < 0 else ""
    amt = abs(micro_usd)
    dollars = amt // MICRO_PER_USD
    rem = amt % MICRO_PER_USD
    if amt < 10_000:
        return f"{sign}${dollars}.{rem:06d}"
    return f"{sign}${dollars}.{rem // 100:04d}"


def resolve_rate(model_id: str) -> ModelRate:
    """Resolve model alias or full ID to its exact ModelRate."""
    normalized = model_id.strip().lower()
    if normalized in OFFICIAL_RATES:
        return OFFICIAL_RATES[normalized]
    if "opus" in normalized and "5-5" in normalized:
        return OFFICIAL_RATES["claude-opus-5-5"]
    if "sonnet" in normalized and "5-5" in normalized:
        return OFFICIAL_RATES["claude-sonnet-5-5"]
    if "fable" in normalized:
        return OFFICIAL_RATES["claude-fable-5-2"]
    if "opus" in normalized:
        return OFFICIAL_RATES["claude-opus-5-6"]
    return OFFICIAL_RATES["claude-sonnet-5-6"]


def calculate_turn_cost_micro(
    model_id: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    ttl: str = "5m",
    discount_bps: int = 10_000,
) -> dict[str, int]:
    """Calculate exact four-part integer micro-USD cost for a single API turn.

    discount_bps=10_000 means 100% official list price; discount_bps=5_000 means 50% PAYG.
    """
    rate = resolve_rate(model_id)
    write_rate = rate.cache_write_1h_per_mtok if ttl == "1h" else rate.cache_write_5m_per_mtok

    in_cost = _mul_div_round(input_tokens, rate.input_per_mtok)
    out_cost = _mul_div_round(output_tokens, rate.output_per_mtok)
    cr_cost = _mul_div_round(cache_read_tokens, rate.cache_read_per_mtok)
    cw_cost = _mul_div_round(cache_write_tokens, write_rate)
    official_total = in_cost + out_cost + cr_cost + cw_cost

    if discount_bps == 10_000:
        discounted_total = official_total
    else:
        discounted_total = (official_total * discount_bps + 5_000) // 10_000

    return {
        "input_micro": in_cost,
        "output_micro": out_cost,
        "cache_read_micro": cr_cost,
        "cache_write_micro": cw_cost,
        "official_total_micro": official_total,
        "discounted_total_micro": discounted_total,
    }


def simulate_session_roi(
    model_id: str = "claude-opus-5-6",
    turns: int = 20,
    prefix_tokens: int = 24_000,
    new_input_per_turn: int = 1_200,
    base_output_per_turn: int = 900,
    effort: str = "medium",
    effort_switches: int = 0,
    ttl: str = "5m",
    sessions_per_month: int = 30,
) -> dict[str, Any]:
    """Simulate a multi-turn Claude 5.6 session with 512-token cache threshold & effort-switch penalty.

    Changing `output_config.effort` mid-session invalidates the prompt cache prefix on Claude 5.6,
    triggering an extra cache write every time effort changes.
    """
    rate = resolve_rate(model_id)
    turns = max(1, turns)
    effort_key = effort.lower() if effort.lower() in EFFORT_MULTIPLIERS else "medium"
    num, den = EFFORT_MULTIPLIERS[effort_key]
    effective_output = (base_output_per_turn * num + den // 2) // den

    cache_eligible = prefix_tokens >= rate.min_cache_tokens
    valid_switches = min(max(0, effort_switches), max(0, turns - 1))

    # Baseline without caching: prefix resent as uncached input every turn
    no_cache_total_micro = 0
    # Cached session with consistent effort (1 initial write + N-1 reads)
    cached_steady_micro = 0
    # Cached session with mid-session effort switches (each switch forces a fresh cache write)
    cached_with_switches_micro = 0

    for t in range(turns):
        # History grows modestly across turns
        growing_prefix = prefix_tokens + t * (new_input_per_turn + effective_output) // 4

        no_cache_turn = calculate_turn_cost_micro(
            rate.model_id,
            input_tokens=growing_prefix + new_input_per_turn,
            output_tokens=effective_output,
            ttl=ttl,
        )["official_total_micro"]
        no_cache_total_micro += no_cache_turn

        if not cache_eligible:
            cached_steady_micro += no_cache_turn
            cached_with_switches_micro += no_cache_turn
            continue

        if t == 0:
            turn_steady = calculate_turn_cost_micro(
                rate.model_id,
                input_tokens=new_input_per_turn,
                output_tokens=effective_output,
                cache_write_tokens=growing_prefix,
                ttl=ttl,
            )["official_total_micro"]
        else:
            turn_steady = calculate_turn_cost_micro(
                rate.model_id,
                input_tokens=new_input_per_turn,
                output_tokens=effective_output,
                cache_read_tokens=growing_prefix,
                ttl=ttl,
            )["official_total_micro"]
        cached_steady_micro += turn_steady

        # Simulate evenly-spaced effort switches busting the cache
        is_switch_turn = False
        if valid_switches > 0 and t > 0:
            step = max(1, (turns - 1) // valid_switches)
            if t % step == 0 and (t // step) <= valid_switches:
                is_switch_turn = True

        if t == 0 or is_switch_turn:
            turn_switched = calculate_turn_cost_micro(
                rate.model_id,
                input_tokens=new_input_per_turn,
                output_tokens=effective_output,
                cache_write_tokens=growing_prefix,
                ttl=ttl,
            )["official_total_micro"]
        else:
            turn_switched = turn_steady
        cached_with_switches_micro += turn_switched

    cache_savings_micro = no_cache_total_micro - cached_steady_micro
    cache_savings_pct = (
        round((cache_savings_micro / no_cache_total_micro) * 100, 1)
        if no_cache_total_micro > 0
        else 0.0
    )
    effort_switch_penalty_micro = cached_with_switches_micro - cached_steady_micro
    payg_50_session_micro = (cached_steady_micro + 1) // 2

    monthly_official_micro = cached_steady_micro * max(1, sessions_per_month)
    monthly_payg_50_micro = payg_50_session_micro * max(1, sessions_per_month)

    return {
        "model_id": rate.model_id,
        "display_name": rate.display_name,
        "turns": turns,
        "effort": effort_key,
        "effective_output_per_turn": effective_output,
        "ttl": ttl,
        "min_cache_tokens": rate.min_cache_tokens,
        "cache_eligible": cache_eligible,
        "no_cache_session_micro": no_cache_total_micro,
        "cached_steady_session_micro": cached_steady_micro,
        "cached_with_switches_session_micro": cached_with_switches_micro,
        "cache_savings_micro": cache_savings_micro,
        "cache_savings_pct": cache_savings_pct,
        "effort_switch_penalty_micro": effort_switch_penalty_micro,
        "payg_50_session_micro": payg_50_session_micro,
        "sessions_per_month": sessions_per_month,
        "monthly_official_micro": monthly_official_micro,
        "monthly_payg_50_micro": monthly_payg_50_micro,
        "vs_pro_20_usd_micro": monthly_payg_50_micro - 20_000_000,
        "vs_max_100_usd_micro": monthly_payg_50_micro - 100_000_000,
        "vs_ultra_200_usd_micro": monthly_payg_50_micro - 200_000_000,
    }
