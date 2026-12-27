---
name: claude-56-migrate
description: Audit a codebase or API payload for Claude Opus 5.6 and Sonnet 5.6 breaking changes (thinking.enabled/disabled, sampling params, between_tools, strict schema nullable, dynamic effort cache-busting, and Claude Code >= 2.1.354 gate), and wire the 5.6 statusLine & PreToolUse safety-net hook.
---

# Claude 5.6 Migration & Safety-Net Skill

Use this skill whenever migrating a project, prompt pipeline, or Claude Code workspace to **Claude Opus 5.6 (`claude-opus-5-6`)** or **Claude Sonnet 5.6 (`claude-sonnet-5-6`)**.

## Checklist

1. **Scan for HTTP 400 Breaking Changes**:
   - Replace `thinking: {"type": "enabled", "budget_tokens": N}` with `thinking: {"type": "adaptive"}` + `output_config: {"effort": "low"|"medium"|"high"|"max"}`.
   - Remove `thinking: {"type": "disabled"}` and use `output_config: {"effort": "low"}`.
   - Remove `between_tools` (dropped in Sonnet 5.6).
   - Strip `temperature`, `top_p`, and `top_k` on all 5.6 calls.
   - Replace `"nullable": true` in strict tool / structured output JSON schemas with JSON Schema union types (`"type": ["string", "null"]`).
2. **Protect 512-Token Prompt Caching (95% Read Discount)**:
   - Keep `output_config.effort` constant within a session; mid-session effort switches invalidate the prompt cache prefix.
   - Ensure system + tool definitions exceed the 512-token cache threshold.
3. **Verify CLI Version & Safety Guardrails**:
   - Confirm `claude --version` is `>= 2.1.354` (recommended `2.1.358`) to avoid HTTP 403 version gates.
   - Run `python3 src/cli.py scan .` and `python3 src/cli.py doctor` for a complete report.
   - Preview statusline + `PreToolUse` safety-net installation with `python3 src/cli.py setup --theme aurora`.
