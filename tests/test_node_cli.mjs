import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { auditSessions, formatUsd, mapBudgetToEffort, migratePayload, renderStatusline } from "../bin/claude-56-toolkit.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");

test("migratePayload fixes all Claude 5.6 breaking changes", () => {
  const legacy = JSON.parse(fs.readFileSync(path.join(root, "examples", "legacy-55-payload.json"), "utf8"));
  const { migrated, findings } = migratePayload(legacy);

  assert.equal(migrated.model, "claude-opus-5-6");
  assert.deepEqual(migrated.thinking, { type: "adaptive" });
  assert.equal(migrated.output_config.effort, "high");
  assert.equal("temperature" in migrated, false);
  assert.equal("top_p" in migrated, false);
  assert.deepEqual(migrated.tools[0].input_schema.properties.assignee.type, ["string", "null"]);
  assert.equal("nullable" in migrated.tools[0].input_schema.properties.assignee, false);
  assert.ok(findings.length >= 5);
});

test("renderStatusline outputs compact 5.6 line without color", () => {
  const out = renderStatusline(
    {
      model: { id: "claude-sonnet-5-6" },
      effort: "low",
      git_branch: "main",
      cost: { total_cost_usd: 0.041 },
      context_window: {
        context_window_size: 1_000_000,
        used_percentage: 64,
        current_usage: { input_tokens: 1000, cache_read_input_tokens: 19000 },
      },
    },
    { theme: "aurora", useColor: false }
  );
  assert.match(out, /Sonnet 5\.6 \[low\]/);
  assert.match(out, /64%/);
  assert.match(out, /❄ 95%/);
  assert.match(out, /\$0\.0410/);
  assert.match(out, /⎇ main/);
});

test("mapBudgetToEffort and formatUsd match exact rules", () => {
  assert.equal(mapBudgetToEffort(1000), "low");
  assert.equal(mapBudgetToEffort(6000), "medium");
  assert.equal(mapBudgetToEffort(20000), "high");
  assert.equal(mapBudgetToEffort(40000), "max");
  assert.equal(formatUsd(200_000), "$0.2000");
  assert.equal(formatUsd(3500), "$0.003500");
});

test("auditSessions parses sample JSONL with exact cache-hit and micro-USD", () => {
  const rep = auditSessions(path.join(root, "examples", "sample-claude-session.jsonl"));
  assert.equal(rep.exists, true);
  assert.equal(rep.turns, 6);
  assert.equal(rep.totals.cache_hit_pct, 66);
  assert.equal(rep.totals.official_usd, "$0.2964");
  assert.equal(rep.totals.payg50_usd, "$0.1482");
  assert.equal(rep.warnings.length, 0);
});
