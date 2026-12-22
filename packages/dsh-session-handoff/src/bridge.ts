/**
 * Bridge runner invoking the Python `session-handoff distill` CLI with 600s timeout
 * and automatic companion `*_stats.json` persistence.
 */

import { spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";
import { defaultStatsPath } from "./preprocess.js";
import type { DistillStats, HandoffPluginConfig } from "./types.js";

export interface BridgeDistillRequest {
  inputs: string[];
  outputPath: string;
  statsPath?: string;
  provider?: string;
  maxBytes?: number;
}

export interface BridgeDistillResponse {
  ok: boolean;
  outputPath: string;
  statsPath: string;
  stats?: DistillStats;
  error?: string;
}

export function runCliDistillBridge(
  req: BridgeDistillRequest,
  config: HandoffPluginConfig,
): BridgeDistillResponse {
  const statsPath = req.statsPath || defaultStatsPath(req.outputPath);
  const maxBytes = req.maxBytes ?? config.maxBytes;
  const provider = req.provider ?? config.provider;

  const args: string[] = [
    "run",
    "--project",
    config.projectRoot,
    "session-handoff",
    "distill",
    "--inputs",
    ...req.inputs,
    "--output",
    req.outputPath,
    "--max-bytes",
    String(maxBytes),
    "--provider",
    provider,
  ];
  if (config.autoWriteStats || req.statsPath) {
    args.push("--stats-json", statsPath);
  }

  fs.mkdirSync(path.dirname(req.outputPath), { recursive: true });

  const proc = spawnSync(config.pythonCommand, args, {
    encoding: "utf-8",
    timeout: Math.max(10, config.timeoutSeconds) * 1000,
    windowsHide: true,
  });

  if (proc.error) {
    return {
      ok: false,
      outputPath: req.outputPath,
      statsPath,
      error: `Failed to spawn ${config.pythonCommand}: ${proc.error.message}`,
    };
  }

  if (proc.status !== 0) {
    return {
      ok: false,
      outputPath: req.outputPath,
      statsPath,
      error: (proc.stderr || proc.stdout || `Exit code ${proc.status}`).trim(),
    };
  }

  let parsedStats: DistillStats | undefined;
  if (fs.existsSync(statsPath)) {
    try {
      parsedStats = JSON.parse(fs.readFileSync(statsPath, "utf-8")) as DistillStats;
    } catch {
      parsedStats = undefined;
    }
  }

  return {
    ok: true,
    outputPath: req.outputPath,
    statsPath,
    stats: parsedStats,
  };
}
