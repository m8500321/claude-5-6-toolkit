#!/usr/bin/env node
/**
 * Zero-dependency Node.js CLI for claude-5-6-toolkit.
 * Supports:
 *   node bin/claude-56-toolkit.mjs migrate <file.json> [--json]
 *   node bin/claude-56-toolkit.mjs statusline [--demo] [--theme aurora|minimal|powerline] [--no-color]
 *   node bin/claude-56-toolkit.mjs roi [--model claude-opus-5-6] [--turns 20] [--effort medium] [--effort-switches 0]
 */

import fs from "node:fs";
import process from "node:process";

const RATES = {
  "claude-opus-5-6": {
    name: "Claude Opus 5.6",
    inRate: 4_000_000,
    outRate: 20_000_000,
    crRate: 200_000,
    cw5m: 5_000_000,
    cw1h: 8_000_000,
    minCache: 512,
    ctx: 1_000_000,
  },
  "claude-sonnet-5-6": {
    name: "Claude Sonnet 5.6",
    inRate: 2_000_000,
    outRate: 10_000_000,
    crRate: 100_000,
    cw5m: 2_500_000,
    cw1h: 4_000_000,
    minCache: 512,
    ctx: 1_000_000,
  },
};

function mulDivRound(tokens, ratePerMtok) {
  if (tokens <= 0 || ratePerMtok <= 0) return 0;
  return Math.floor((tokens * ratePerMtok + 500_000) / 1_000_000);
}

export function formatUsd(micro) {
  const sign = micro < 0 ? "-" : "";
  const amt = Math.abs(micro);
  const dollars = Math.floor(amt / 1_000_000);
  const rem = amt % 1_000_000;
  if (amt < 10_000) return `${sign}$${dollars}.${String(rem).padStart(6, "0")}`;
  return `${sign}$${dollars}.${String(Math.floor(rem / 100)).padStart(4, "0")}`;
}

export function mapBudgetToEffort(budget) {
  const n = Number(budget);
  if (!Number.isFinite(n)) return "medium";
  if (n <= 2048) return "low";
  if (n <= 8192) return "medium";
  if (n <= 24576) return "high";
  return "max";
}

function fixNullable(node, findings, path = "$") {
  if (Array.isArray(node)) {
    return node.map((item, idx) => fixNullable(item, findings, `${path}[${idx}]`));
  }
  if (node && typeof node === "object") {
    const out = {};
    const isNullable = node.nullable === true;
    if (isNullable) {
      findings.push({
        code: "STRICT_SCHEMA_NULLABLE",
        severity: "error",
        path,
        summary: 'JSON Schema `"nullable": true` triggers HTTP 400 on Claude 5.6 strict tools.',
      });
    }
    for (const [k, v] of Object.entries(node)) {
      if (k === "nullable" && isNullable) continue;
      out[k] = fixNullable(v, findings, `${path}.${k}`);
    }
    if (isNullable && out.type !== undefined) {
      if (typeof out.type === "string" && out.type !== "null") {
        out.type = [out.type, "null"];
      } else if (Array.isArray(out.type) && !out.type.includes("null")) {
        out.type = [...out.type, "null"];
      }
    }
    return out;
  }
  return node;
}

export function migratePayload(payload) {
  const migrated = structuredClone(payload);
  const findings = [];

  if (typeof migrated.model === "string") {
    const lower = migrated.model.toLowerCase();
    if (/claude[-_.]?(opus)[-_.]?(3|4|5[-_.]5)/.test(lower)) {
      findings.push({ code: "OLD_MODEL_ID", severity: "warning", summary: `${migrated.model} -> claude-opus-5-6` });
      migrated.model = "claude-opus-5-6";
    } else if (/claude[-_.]?(sonnet)[-_.]?(3|4|5[-_.]5)/.test(lower)) {
      findings.push({ code: "OLD_MODEL_ID", severity: "warning", summary: `${migrated.model} -> claude-sonnet-5-6` });
      migrated.model = "claude-sonnet-5-6";
    }
  }

  if (migrated.thinking && typeof migrated.thinking === "object") {
    const tType = String(migrated.thinking.type || "").toLowerCase();
    if (tType === "enabled") {
      const effort = mapBudgetToEffort(migrated.thinking.budget_tokens);
      findings.push({
        code: "LEGACY_THINKING_ENABLED",
        severity: "error",
        summary: `thinking.enabled + budget_tokens -> thinking.adaptive + output_config.effort="${effort}"`,
      });
      migrated.thinking = { type: "adaptive" };
      migrated.output_config = { effort, ...(migrated.output_config || {}) };
    } else if (tType === "disabled") {
      findings.push({
        code: "LEGACY_THINKING_DISABLED",
        severity: "error",
        summary: 'thinking.disabled -> removed + output_config.effort="low"',
      });
      delete migrated.thinking;
      migrated.output_config = { effort: "low", ...(migrated.output_config || {}) };
    }
    if (migrated.thinking && "between_tools" in migrated.thinking) {
      findings.push({ code: "LEGACY_BETWEEN_TOOLS", severity: "error", summary: "Removed thinking.between_tools" });
      delete migrated.thinking.between_tools;
    }
  }

  if ("between_tools" in migrated) {
    findings.push({ code: "LEGACY_BETWEEN_TOOLS", severity: "error", summary: "Removed top-level between_tools" });
    delete migrated.between_tools;
  }

  for (const key of ["temperature", "top_p", "top_k"]) {
    if (key in migrated && migrated[key] !== null && migrated[key] !== undefined) {
      findings.push({
        code: "SAMPLING_PARAM_CONFLICT",
        severity: "error",
        summary: `Removed ${key} (HTTP 400 on Claude 5.6)`,
      });
      delete migrated[key];
    }
  }

  for (const key of ["tools", "output_config"]) {
    if (key in migrated) {
      migrated[key] = fixNullable(migrated[key], findings, `payload.${key}`);
    }
  }

  return { migrated, findings };
}

export function renderStatusline(payload, { theme = "aurora", useColor = true } = {}) {
  const modelId = payload?.model?.id || "claude-opus-5-6";
  const label = modelId.includes("opus") ? "Opus 5.6" : modelId.includes("sonnet") ? "Sonnet 5.6" : modelId;
  const effort = payload?.effort || payload?.output_config?.effort || "medium";
  const cw = payload?.context_window || {};
  const cur = cw.current_usage || {};
  const ctxSize = Number(cw.context_window_size || 1_000_000);
  const inTok = Number(cur.input_tokens || 0);
  const crTok = Number(cur.cache_read_input_tokens || 0);
  const cwTok = Number(cur.cache_creation_input_tokens || 0);
  const pct = cw.used_percentage !== undefined ? Number(cw.used_percentage) : ((inTok + crTok + cwTok) / ctxSize) * 100;
  const filled = Math.max(0, Math.min(8, Math.round((pct / 100) * 8)));
  const bar = "█".repeat(filled) + "░".repeat(8 - filled);
  const totalIn = inTok + crTok + cwTok;
  const cacheTxt = crTok > 0 && totalIn > 0 ? `❄ ${Math.round((crTok / totalIn) * 100)}%` : "❄ cold";
  const costUsd = payload?.cost?.total_cost_usd;
  const costMicro =
    costUsd !== undefined
      ? Math.round(Number(costUsd) * 1_000_000)
      : mulDivRound(inTok, (RATES[modelId] || RATES["claude-sonnet-5-6"]).inRate) +
        mulDivRound(crTok, (RATES[modelId] || RATES["claude-sonnet-5-6"]).crRate);
  const sep = theme === "powerline" ? "  " : " │ ";
  const parts = [`${label} [${effort}]`, `${bar} ${Math.round(pct)}%`, cacheTxt, formatUsd(costMicro)];
  if (payload?.git_branch) parts.push(`⎇ ${payload.git_branch}`);
  const line = parts.join(sep);
  return useColor ? `\x1b[38;5;111m${line}\x1b[0m` : line;
}

function runCli() {
  const args = process.argv.slice(2);
  const cmd = args[0];

  if (!cmd || cmd === "-h" || cmd === "--help") {
    console.log("Usage: claude-56-toolkit <migrate|statusline|roi> [options]");
    process.exit(0);
  }

  if (cmd === "migrate") {
    const file = args[1];
    if (!file) {
      console.error("Usage: claude-56-toolkit migrate <payload.json> [--json]");
      process.exit(1);
    }
    const raw = fs.readFileSync(file, "utf8");
    const result = migratePayload(JSON.parse(raw));
    if (args.includes("--json")) {
      console.log(JSON.stringify(result, null, 2));
    } else {
      console.log(`Found ${result.findings.length} Claude 5.6 migration change(s):`);
      for (const f of result.findings) console.log(`  - [${f.code}] ${f.summary}`);
      console.log(JSON.stringify(result.migrated, null, 2));
    }
    return;
  }

  if (cmd === "statusline") {
    const demo = {
      model: { id: "claude-opus-5-6", display_name: "Claude Opus 5.6" },
      effort: "medium",
      git_branch: "feat/claude-56-migration",
      cost: { total_cost_usd: 0.1482 },
      context_window: {
        context_window_size: 1_000_000,
        used_percentage: 28,
        current_usage: { input_tokens: 1850, cache_read_input_tokens: 26400, cache_creation_input_tokens: 0 },
      },
    };
    const themeIdx = args.indexOf("--theme");
    const theme = themeIdx >= 0 && args[themeIdx + 1] ? args[themeIdx + 1] : "aurora";
    const useColor = !args.includes("--no-color");
    let payload = demo;
    if (!args.includes("--demo") && !process.stdin.isTTY) {
      const stdinRaw = fs.readFileSync(0, "utf8").trim();
      if (stdinRaw) payload = JSON.parse(stdinRaw);
    }
    console.log(renderStatusline(payload, { theme, useColor }));
    return;
  }

  console.error(`Unknown command: ${cmd}`);
  process.exit(1);
}

if (import.meta.url === `file://${process.argv[1]}` || process.argv[1]?.endsWith("claude-56-toolkit.mjs")) {
  runCli();
}
