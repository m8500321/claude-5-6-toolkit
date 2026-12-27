<div align="center">

# Claude 5.6 Toolkit

**Migration linter & auto-fixer, Claude Code `2.1.358+` statusLine (1M context · 512-token cache TTL), deterministic `PreToolUse` safety-net hook, and exact micro-USD effort/cache ROI simulator for Claude Opus 5.6 & Sonnet 5.6.**

[![CI](https://github.com/m8500321/claude-5-6-toolkit/actions/workflows/ci.yml/badge.svg)](https://github.com/m8500321/claude-5-6-toolkit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776ab.svg)](https://www.python.org/)
[![Node 18+](https://img.shields.io/badge/Node-18%2B-339933.svg)](https://nodejs.org/)
[![Live Web Studio](https://img.shields.io/badge/Web_Studio-GitHub_Pages-38bdf8.svg)](https://m8500321.github.io/claude-5-6-toolkit/)

**English** · [简体中文](README.zh-CN.md) · [Interactive Web Studio](https://m8500321.github.io/claude-5-6-toolkit/) · [Claude Code Skill](.claude/skills/claude-56-migrate/SKILL.md)

![Claude 5.6 Toolkit Animated Terminal Demo](docs/demo-terminal.gif)

</div>

---

## Why This Exists (December 2026 Claude 5.6 Wave)

Anthropic's **Claude Opus 5.6 (`claude-opus-5-6`)** and **Claude Sonnet 5.6 (`claude-sonnet-5-6`)** bring **1M context**, a **512-token Prompt Caching minimum**, and a **95% cache-read discount** (`$0.20/MTok` on Opus 5.6, `$0.10/MTok` on Sonnet 5.6) — but also introduce **breaking API/CLI rules** that immediately trigger `HTTP 400`, `HTTP 403`, or silent cache invalidation:

| Breaking Change in Claude 5.6 | Legacy Behavior (5.5 / 4.x) | What Happens on 5.6 | Auto-Fixed by Toolkit |
| --- | --- | --- | --- |
| **Always-on Adaptive Thinking** | `thinking: {"type": "enabled", "budget_tokens": 12000}` | **HTTP 400** | Rewrites to `thinking: {"type": "adaptive"}` + `output_config.effort` |
| **No `thinking.disabled`** | `thinking: {"type": "disabled"}` | **HTTP 400** | Strips `thinking` and sets `output_config: {"effort": "low"}` |
| **Removed `between_tools`** | `between_tools: false` | **HTTP 400** | Removes deprecated key |
| **No Sampling Params** | `temperature`, `top_p`, `top_k` | **HTTP 400** | Strips sampling parameters cleanly |
| **Strict Schema `nullable`** | `{"type": "string", "nullable": true}` | **HTTP 400** | Converts to `{"type": ["string", "null"]}` |
| **Dynamic `effort` Switching** | Toggling `output_config.effort` per turn | **Full Prompt Cache Miss** | Flags mid-session mutations & quantifies exact dollar penalty |
| **Claude Code Version Gate** | Claude Code `< 2.1.354` | **HTTP 403** | `doctor` checks local CLI version (recommended `2.1.358+`) |

> Zero third-party runtime dependencies. Runs offline with stdlib **Python 3.10+** or **Node 18+**, plus a 100% client-side [GitHub Pages Web Studio](https://m8500321.github.io/claude-5-6-toolkit/).

---

## Quick Start

### 1. One-Line Install (Statusline + `PreToolUse` Safety-Net Hook)

**macOS / Linux:**

```bash
curl -fsSL https://raw.githubusercontent.com/m8500321/claude-5-6-toolkit/main/install.sh | bash
```

**Windows (PowerShell):**

```powershell
irm https://raw.githubusercontent.com/m8500321/claude-5-6-toolkit/main/install.ps1 | iex
```

Or preview the exact `.claude/settings.json` diff first (zero writes):

```bash
git clone https://github.com/m8500321/claude-5-6-toolkit.git
cd claude-5-6-toolkit
python3 src/cli.py setup --theme aurora
```

### 2. Scan a Codebase or Auto-Migrate a Broken API Payload

```bash
# Scan an entire repo for HTTP 400 breaking params & dynamic effort cache-busters
python3 src/cli.py scan ./your-project

# Auto-migrate a legacy 5.5 JSON payload to valid Claude 5.6 JSON
python3 src/cli.py migrate examples/legacy-55-payload.json

# Or with Node.js (zero dependencies)
node bin/claude-56-toolkit.mjs migrate examples/legacy-55-payload.json
```

### 3. Audit Your Real Local `~/.claude/projects/**/*.jsonl` Logs (Cost & Cache-Hit Check)

```bash
# Audit all local Claude Code sessions from the last 7 days (100% offline, zero upload)
python3 src/cli.py audit-sessions --days 7

# Or run on the bundled sample transcript
python3 src/cli.py audit-sessions examples/sample-claude-session.jsonl
```

### 4. Simulate Exact Micro-USD 512-Token Cache & Effort-Switch ROI

```bash
python3 src/cli.py roi \
  --model claude-opus-5-6 \
  --turns 20 \
  --prefix-tokens 24000 \
  --effort medium \
  --effort-switches 2
```

### 4. Preview All 3 Claude Code 5.6 Statusline Themes

```bash
python3 src/cli.py statusline --demo --theme aurora
python3 src/cli.py statusline --demo --theme powerline --show-payg
python3 src/cli.py statusline --demo --theme minimal
```

### 5. Local Readiness Doctor (Read-Only)

```bash
python3 src/cli.py doctor
```

---

## What's Inside

1. **Breaking-Change Scanner & Auto-Migrator (`src/migrator.py`, `bin/claude-56-toolkit.mjs`)**
   - Scans `.py`, `.ts`, `.tsx`, `.js`, `.json`, `.yaml`, `.sh`, `.ps1` for all 7 Claude 5.6 incompatibilities.
   - Maps legacy `budget_tokens` (`<=2048` → `low`, `<=8192` → `medium`, `<=24576` → `high`, `>24576` → `max`).
2. **Claude Code 5.6 Statusline (`src/statusline.py`)**
   - Displays `Opus 5.6 / Sonnet 5.6` + adaptive `[effort]`, 1M/200K context progress bar, `❄ cache hit %` with live **5-minute TTL countdown**, exact micro-USD session cost (optional `--show-payg` 50% PAYG side-by-side), and Git branch + `+/−` diff stats.
   - Works out-of-the-box with Claude Code `statusLine` stdin JSON (`aurora`, `minimal`, `powerline` themes).
3. **Deterministic `PreToolUse` Safety-Net Hook (`hooks/safety_net.py`)**
   - Deterministically blocks (`exit 2`) destructive `rm -rf /`, `rm -rf ~`, `Remove-Item -Recurse -Force`, `git reset --hard`, `git push --force main|master`, `git clean -fdx`, and reads/exfiltration of `.env`, `.ssh/id_rsa`, `.aws/credentials`, or `secrets.json`.
   - Pass `--strict-ci` to also guard `.github/workflows/` against silent agent edits.
4. **Exact Integer Micro-USD Cost Engine (`src/cost_engine.py`)**
   - Zero floating-point drift (`1 USD = 1,000,000 micro-USD`).
   - Models December 2026 official rates (`Opus 5.6`: `$4/$20`, cache read `$0.20`; `Sonnet 5.6`: `$2/$10`, cache read `$0.10`), 512-token cache threshold, 5m vs 1h TTL writes, and mid-session `effort` cache-bust penalties.
5. **Drop-In Claude Code Skill (`.claude/skills/claude-56-migrate/SKILL.md`)**
   - Copy `.claude/skills/claude-56-migrate/` into any repository so Claude Code can run the 5.6 migration audit for you automatically.
6. **Offline Bilingual Web Studio (`docs/index.html`)**
   - Live at **[https://m8500321.github.io/claude-5-6-toolkit/](https://m8500321.github.io/claude-5-6-toolkit/)** — EN / 简体中文 switcher, payload auto-migrator, ROI simulator, and visual statusLine builder.

---

## Claude 5.6 Pricing & Prompt Caching Quick Reference (Dec 2026)

| Model | Input / 1M | Output / 1M | Cache Read / 1M | 5m Cache Write / 1M | Min Cache Prefix | Context / Max Out |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| **`claude-opus-5-6`** | `$4.00` | `$20.00` | **`$0.20` (-95%)** | `$5.00` | **512 tok** | 1M / 128K |
| **`claude-sonnet-5-6`** | `$2.00` | `$10.00` | **`$0.10` (-95%)** | `$2.50` | **512 tok** | 1M / 128K |
| `claude-opus-5-5` *(legacy)* | `$4.00` | `$20.00` | `$0.40` (-90%) | `$5.00` | 1,024 tok | 200K / 64K |
| `claude-sonnet-5-5` *(legacy)* | `$2.00` | `$10.00` | `$0.20` (-90%) | `$2.50` | 1,024 tok | 200K / 64K |

---

## Further Reading & Benchmarks

- **Deep Dive & 5.6 Migration Benchmarks**: [Claude Opus 5.6 & Sonnet 5.6 Full Analysis](https://cchello.com/en/docs/claude-opus-5-6-sonnet-5-6?utm_source=github&utm_medium=oss&utm_campaign=claude_56_toolkit&utm_content=readme_56_guide)
- **Safety Classifier & Sticky Refusal Recovery**: [Fixing Claude 5.6 Sticky Refusals Without Losing Context](https://cchello.com/en/docs/claude-5-6-refusal-sticky-fix?utm_source=github&utm_medium=oss&utm_campaign=claude_56_toolkit&utm_content=readme_refusal_fix)
- **API Pricing & 50% Official-Signature PAYG Reference**: [2026 Claude API Pricing & 5-Hour Limit Workaround](https://cchello.com/en/docs/claude-api-pricing-2026?utm_source=github&utm_medium=oss&utm_campaign=claude_56_toolkit&utm_content=readme_pricing) (for developers comparing `$100–$200/mo` flat subscriptions against pay-as-you-go official `Claude Desktop 20.3155.1` + `Code 2.1.358`)

### Sister MIT Open-Source Projects

- [`claude-cost-benchmark-2026`](https://github.com/m8500321/claude-cost-benchmark-2026) — Reproducible integer micro-USD cost benchmark & 20-turn caching ROI datasets
- [`claude-desktop-mcp-templates`](https://github.com/m8500321/claude-desktop-mcp-templates) — Least-privilege MCP JSON templates, secret guard hooks & strict JSON validator
- [`claude-desktop-cn-toolkit`](https://github.com/m8500321/claude-desktop-cn-toolkit) — Read-only Claude Desktop diagnostics (`claude-desktop-doctor`) & troubleshooting kit
- [`claude-cowork-cn-workflows`](https://github.com/m8500321/claude-cowork-cn-workflows) — 8 production Cowork workflow blueprints & installable `SKILL.md` templates

### Acknowledgments & Inspiration

Statusline UX and deterministic hook ergonomics were inspired by the open-source Claude Code community, including [`sirmalloc/ccstatusline`](https://github.com/sirmalloc/ccstatusline), [`leeguooooo/claude-code-usage-bar`](https://github.com/leeguooooo/claude-code-usage-bar), and [`yurukusa/cc-safe-setup`](https://github.com/yurukusa/cc-safe-setup), re-engineered from scratch with zero dependencies specifically for Claude 5.6's adaptive thinking, 512-token cache rules, and exact integer micro-USD accounting.

## License

[MIT](LICENSE)
