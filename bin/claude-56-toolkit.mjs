#!/usr/bin/env node
/**
 * Zero-dependency Node.js CLI for claude-5-6-toolkit (npm-ready: `npx claude-5-6-toolkit`).
 *
 * Commands:
 *   audit-sessions [path] [--days N] [--json]   Audit local ~/.claude/projects JSONL cost & cache hit %
 *   migrate <file.json> [--json]                Auto-fix Claude 5.6 HTTP 400 breaking payload fields
 *   roi [--model ...] [--turns 20] [--effort medium] [--effort-switches 0] [--json]
 *   statusline [--demo] [--theme aurora|minimal|powerline] [--no-color] [--show-payg]
 *   doctor [--json]                             Read-only check for Claude Code >= 2.1.354 gate & settings
 */

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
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
  "claude-opus-5-5": {
    name: "Claude Opus 5.5",
    inRate: 4_000_000,
    outRate: 20_000_000,
    crRate: 400_000,
    cw5m: 5_000_000,
    cw1h: 8_000_000,
    minCache: 1024,
    ctx: 200_000,
  },
  "claude-sonnet-5-5": {
    name: "Claude Sonnet 5.5",
    inRate: 2_000_000,
    outRate: 10_000_000,
    crRate: 200_000,
    cw5m: 2_500_000,
    cw1h: 4_000_000,
    minCache: 1024,
    ctx: 200_000,
  },
  "claude-fable-5-2": {
    name: "Claude Fable 5.2",
    inRate: 1_000_000,
    outRate: 5_000_000,
    crRate: 100_000,
    cw5m: 1_250_000,
    cw1h: 2_000_000,
    minCache: 1024,
    ctx: 200_000,
  },
};

function resolveRate(modelId) {
  const m = String(modelId || "").trim().toLowerCase();
  if (RATES[m]) return RATES[m];
  if (m.includes("opus") && m.includes("5-5")) return RATES["claude-opus-5-5"];
  if (m.includes("sonnet") && m.includes("5-5")) return RATES["claude-sonnet-5-5"];
  if (m.includes("fable")) return RATES["claude-fable-5-2"];
  if (m.includes("opus")) return RATES["claude-opus-5-6"];
  return RATES["claude-sonnet-5-6"];
}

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

function fixNullable(node, findings, pathStr = "$") {
  if (Array.isArray(node)) {
    return node.map((item, idx) => fixNullable(item, findings, `${pathStr}[${idx}]`));
  }
  if (node && typeof node === "object") {
    const out = {};
    const isNullable = node.nullable === true;
    if (isNullable) {
      findings.push({
        code: "STRICT_SCHEMA_NULLABLE",
        severity: "error",
        path: pathStr,
        summary: 'JSON Schema `"nullable": true` triggers HTTP 400 on Claude 5.6 strict tools.',
      });
    }
    for (const [k, v] of Object.entries(node)) {
      if (k === "nullable" && isNullable) continue;
      out[k] = fixNullable(v, findings, `${pathStr}.${k}`);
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

function walkJsonlFiles(rootPath) {
  if (!fs.existsSync(rootPath)) return [];
  const stat = fs.statSync(rootPath);
  if (stat.isFile()) return [rootPath];
  const out = [];
  const stack = [rootPath];
  while (stack.length) {
    const dir = stack.pop();
    let entries;
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      continue;
    }
    for (const ent of entries) {
      const full = path.join(dir, ent.name);
      if (ent.isDirectory()) stack.push(full);
      else if (ent.isFile() && ent.name.endsWith(".jsonl")) out.push(full);
    }
  }
  return out.sort();
}

export function auditSessions(targetPath, { days = null } = {}) {
  const defaultDir = process.env.CLAUDE_CONFIG_DIR
    ? path.join(process.env.CLAUDE_CONFIG_DIR, "projects")
    : path.join(os.homedir(), ".claude", "projects");
  const root = targetPath ? path.resolve(targetPath) : defaultDir;
  if (!fs.existsSync(root)) {
    return {
      root,
      exists: false,
      files_scanned: 0,
      turns: 0,
      totals: {},
      by_model: {},
      warnings: [`Directory or file not found: ${root}`],
    };
  }

  const files = walkJsonlFiles(root);
  const cutoffMs = days && days > 0 ? Date.now() - days * 86_400_000 : null;
  const seen = new Set();
  let turns = 0, totIn = 0, totOut = 0, totCr = 0, totCw = 0, totOff = 0, totPayg = 0;
  const byModel = {};

  for (const file of files) {
    let text;
    try {
      text = fs.readFileSync(file, "utf8");
    } catch {
      continue;
    }
    for (const line of text.split(/\r?\n/)) {
      const s = line.trim();
      if (!s.startsWith("{")) continue;
      let obj;
      try {
        obj = JSON.parse(s);
      } catch {
        continue;
      }
      const msg = obj.message && typeof obj.message === "object" ? obj.message : null;
      const u = (msg && msg.usage) || obj.usage;
      if (!u || typeof u !== "object") continue;

      const rid = String(obj.requestId || (msg && msg.id) || "");
      if (rid) {
        if (seen.has(rid)) continue;
        seen.add(rid);
      }
      if (cutoffMs && obj.timestamp) {
        const tsMs = Date.parse(obj.timestamp);
        if (Number.isFinite(tsMs) && tsMs < cutoffMs) continue;
      }

      const inp = Math.max(0, Number(u.input_tokens || 0));
      const out = Math.max(0, Number(u.output_tokens || 0));
      const cr = Math.max(0, Number(u.cache_read_input_tokens || 0));
      const cw = Math.max(0, Number(u.cache_creation_input_tokens || 0));
      if (inp + out + cr + cw <= 0) continue;

      const model = String((msg && msg.model) || obj.model || "claude-sonnet-5-6");
      const r = resolveRate(model);
      const offCost =
        mulDivRound(inp, r.inRate) +
        mulDivRound(out, r.outRate) +
        mulDivRound(cr, r.crRate) +
        mulDivRound(cw, r.cw5m);
      const paygCost = Math.floor((offCost + 1) / 2);

      turns++;
      totIn += inp;
      totOut += out;
      totCr += cr;
      totCw += cw;
      totOff += offCost;
      totPayg += paygCost;

      if (!byModel[model]) {
        byModel[model] = { turns: 0, input: 0, output: 0, cache_read: 0, cache_write: 0, official_micro: 0, payg50_micro: 0 };
      }
      byModel[model].turns += 1;
      byModel[model].input += inp;
      byModel[model].output += out;
      byModel[model].cache_read += cr;
      byModel[model].cache_write += cw;
      byModel[model].official_micro += offCost;
      byModel[model].payg50_micro += paygCost;
    }
  }

  const promptTotal = totIn + totCr + totCw;
  const cacheHitPct = promptTotal > 0 ? Number(((totCr / promptTotal) * 100).toFixed(1)) : 0;
  const cacheWritePct = promptTotal > 0 ? Number(((totCw / promptTotal) * 100).toFixed(1)) : 0;
  const warnings = [];
  if (turns >= 5 && promptTotal > 10_000) {
    if (totCr === 0) {
      warnings.push("Zero cache_read_input_tokens observed across 5+ turns — check if a relay strips cache_control or prefix < 512 tokens.");
    } else if (cacheHitPct < 50) {
      warnings.push(`Low Prompt Caching hit ratio (${cacheHitPct}%). Frequent effort switches or >5m idle gaps may bust your 5.6 cache.`);
    }
    if (turns >= 8 && cacheWritePct > 35) {
      warnings.push(`High cache-write share (${cacheWritePct}%). Pin one output_config.effort tier per session.`);
    }
  }

  return {
    root,
    exists: true,
    files_scanned: files.length,
    turns,
    totals: {
      input_tokens: totIn,
      output_tokens: totOut,
      cache_read_tokens: totCr,
      cache_write_tokens: totCw,
      prompt_total_tokens: promptTotal,
      cache_hit_pct: cacheHitPct,
      cache_write_ratio_pct: cacheWritePct,
      official_micro_usd: totOff,
      official_usd: formatUsd(totOff),
      payg50_micro_usd: totPayg,
      payg50_usd: formatUsd(totPayg),
    },
    by_model: byModel,
    warnings,
  };
}

export function renderStatusline(payload, { theme = "aurora", useColor = true, showPayg = false } = {}) {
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
  const r = resolveRate(modelId);
  const costMicro =
    costUsd !== undefined
      ? Math.round(Number(costUsd) * 1_000_000)
      : mulDivRound(inTok, r.inRate) + mulDivRound(crTok, r.crRate);
  const costStr = showPayg ? `${formatUsd(costMicro)} (50%: ${formatUsd(Math.floor((costMicro + 1) / 2))})` : formatUsd(costMicro);
  const sep = theme === "powerline" ? "  " : " │ ";
  const parts = [`${label} [${effort}]`, `${bar} ${Math.round(pct)}%`, cacheTxt, costStr];
  if (payload?.git_branch) parts.push(`⎇ ${payload.git_branch}`);
  const line = parts.join(sep);
  return useColor ? `\x1b[38;5;111m${line}\x1b[0m` : line;
}

function runDoctor() {
  const probe = spawnSync("claude", ["--version"], { encoding: "utf8", timeout: 4000 });
  const raw = !probe.error && probe.status === 0 ? (probe.stdout || probe.stderr || "").trim() : "";
  const m = raw.match(/(\d+)\.(\d+)\.(\d+)/);
  const ok = m ? Number(m[1]) > 2 || (Number(m[1]) === 2 && (Number(m[2]) > 1 || (Number(m[2]) === 1 && Number(m[3]) >= 354))) : false;
  const settingsPath = path.join(os.homedir(), ".claude", "settings.json");
  return {
    claude_cli: raw || "not found",
    meets_56_gate: ok,
    recommended: "Claude Code 2.1.358+ / Desktop 20.3155.1",
    settings_exists: fs.existsSync(settingsPath),
    settings_path: settingsPath,
  };
}

function getFlag(args, name, fallback = null) {
  const idx = args.indexOf(name);
  return idx >= 0 && args[idx + 1] !== undefined ? args[idx + 1] : fallback;
}

function runCli() {
  const args = process.argv.slice(2);
  const cmd = args[0];

  if (!cmd || cmd === "-h" || cmd === "--help") {
    console.log("claude-5-6-toolkit v1.2.0 (MIT, zero deps)\n");
    console.log("Usage:");
    console.log("  claude-56-toolkit audit-sessions [path] [--days 7] [--json]");
    console.log("  claude-56-toolkit migrate <payload.json> [--json]");
    console.log("  claude-56-toolkit statusline [--demo] [--theme aurora|minimal|powerline] [--show-payg] [--no-color]");
    console.log("  claude-56-toolkit doctor [--json]");
    process.exit(0);
  }

  if (cmd === "audit-sessions") {
    const posTarget = args[1] && !args[1].startsWith("-") ? args[1] : null;
    const daysRaw = getFlag(args, "--days", null);
    const days = daysRaw ? Number(daysRaw) : null;
    const rep = auditSessions(posTarget, { days });
    if (args.includes("--json")) {
      console.log(JSON.stringify(rep, null, 2));
      return;
    }
    if (!rep.exists) {
      console.log(`[INFO] ${rep.warnings[0]}`);
      console.log("Tip: pass a .jsonl file path to audit directly.");
      return;
    }
    const t = rep.totals;
    console.log(`=== Claude Code Local Session & Cache Audit (${rep.files_scanned} file(s), ${rep.turns} turn(s)) ===`);
    console.log(`  Source:             ${rep.root}`);
    console.log(`  Prompt Cache Hit:   ${t.cache_hit_pct}%  (cache_read=${t.cache_read_tokens.toLocaleString()} / prompt_total=${t.prompt_total_tokens.toLocaleString()})`);
    console.log(`  Official API Cost:  ${t.official_usd} (${t.official_micro_usd.toLocaleString()} micro-USD)`);
    console.log(`  50% PAYG Reference: ${t.payg50_usd} (${t.payg50_micro_usd.toLocaleString()} micro-USD)`);
    for (const [m, b] of Object.entries(rep.by_model)) {
      console.log(`    - ${m.padEnd(20)} turns=${String(b.turns).padEnd(4)} cr=${b.cache_read.toLocaleString().padEnd(10)} official=${formatUsd(b.official_micro)}`);
    }
    for (const w of rep.warnings) console.log(`  [!] ${w}`);
    return;
  }

  if (cmd === "migrate") {
    const file = args[1];
    if (!file) {
      console.error("Usage: claude-56-toolkit migrate <payload.json> [--json]");
      process.exit(1);
    }
    const result = migratePayload(JSON.parse(fs.readFileSync(file, "utf8")));
    if (args.includes("--json")) {
      console.log(JSON.stringify(result, null, 2));
    } else {
      console.log(`Found ${result.findings.length} Claude 5.6 migration change(s):`);
      for (const f of result.findings) console.log(`  - [${f.code}] ${f.summary}`);
      console.log(JSON.stringify(result.migrated, null, 2));
    }
    return;
  }

  if (cmd === "doctor") {
    const doc = runDoctor();
    if (args.includes("--json")) {
      console.log(JSON.stringify(doc, null, 2));
    } else {
      console.log("=== Claude 5.6 Doctor (Node Read-Only) ===");
      console.log(`  Claude CLI: ${doc.claude_cli} (5.6 gate >= 2.1.354: ${doc.meets_56_gate ? "PASS" : "WARN/FAIL"})`);
      console.log(`  Settings:   ${doc.settings_path} (${doc.settings_exists ? "found" : "not initialized"})`);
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
    const theme = getFlag(args, "--theme", "aurora");
    const useColor = !args.includes("--no-color");
    const showPayg = args.includes("--show-payg");
    let payload = demo;
    if (!args.includes("--demo") && !process.stdin.isTTY) {
      const stdinRaw = fs.readFileSync(0, "utf8").trim();
      if (stdinRaw) payload = JSON.parse(stdinRaw);
    }
    console.log(renderStatusline(payload, { theme, useColor, showPayg }));
    return;
  }

  console.error(`Unknown command: ${cmd}`);
  process.exit(1);
}

if (import.meta.url === `file://${process.argv[1]}` || process.argv[1]?.endsWith("claude-56-toolkit.mjs")) {
  runCli();
}
