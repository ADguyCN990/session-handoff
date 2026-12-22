/**
 * DeepSeek Harness (dsh 0.3.0+) / Cordis plugin entry point for Session Handoff (v0.2.3).
 *
 * Compliant with DSH 0.3.0-rc.2 `assertToolDefinition` (`parameters` + `output: { schema, render }`)
 * and native `ctx.llm.stream({ provider, model, system, messages })`.
 *
 * Supports 4-value routing (`auto | dsh | external | antigravity`):
 * - `dsh`: Pure TypeScript native distillation via Cordis `ctx.llm` (0 Python / 0 uv required)
 * - `external` / `antigravity`: Python CLI bridge (`bridge.ts`)
 * - `auto` (default): `ctx.llm ("dsh")` -> external API key (`"external"`) -> `agy` CLI (`"antigravity"`)
 */

import { spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { runCliDistillBridge } from "./bridge.js";
import {
  distillWithDshLlm,
  findMissingTailEntities,
  invokeDshLlm,
  isLlmServiceUsable,
} from "./llm_adapter.js";
import { defaultStatsPath, enforceUtf8ByteBudget, preprocessSessions } from "./preprocess.js";
import type {
  ContentBlock,
  CordisContext,
  CordisToolSpec,
  HandoffPluginConfig,
  HandoffProvider,
  SessionInput,
  ToolOutputDefinition,
} from "./types.js";

export const name = "session-handoff";
export const version = "0.2.3";
export const reusable = false;
// Cordis requires array syntax for `inject`; optional `llm` is dynamically probed via `ctx.get?.("llm") ?? ctx.llm`.
export const inject = ["tools"] as const;

export function getCtxLlm(ctx: CordisContext): import("./types.js").CordisLlmService | undefined {
  const fromGetter = typeof ctx.get === "function" ? ctx.get("llm") : undefined;
  const candidate = (fromGetter ?? ctx.llm) as import("./types.js").CordisLlmService | undefined;
  return isLlmServiceUsable(candidate) ? candidate : undefined;
}

export const DEFAULT_CONFIG: HandoffPluginConfig = {
  provider: "auto",
  maxBytes: 15_360,
  timeoutSeconds: 600,
  autoWriteStats: true,
  pythonCommand: "uv",
  projectRoot: "../..",
};

export interface ProviderProbeEnv {
  env?: Record<string, string | undefined>;
  agyPath?: string | null;
}

function createJsonToolOutput(): ToolOutputDefinition {
  return {
    schema: {
      type: "object",
      additionalProperties: true,
    },
    // DSH 0.3.0 contract: render(args, value) -> ContentBlock[]; 2nd param is the tool result!
    render: (_args: unknown, value: unknown): ContentBlock[] => [
      {
        type: "text",
        text: typeof value === "string" ? value : JSON.stringify(value, null, 2),
      },
    ],
  };
}

export function hasExternalApiKey(env: Record<string, string | undefined> = process.env): boolean {
  for (const key of ["HANDOFF_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY"]) {
    const val = (env[key] ?? "").trim();
    if (val && !(val.startsWith("${") && val.endsWith("}"))) {
      return true;
    }
  }
  return false;
}

export function detectAgyCli(env: Record<string, string | undefined> = process.env): string | null {
  const override = (env.AGY_CLI_PATH ?? "").trim();
  if (override && fs.existsSync(override)) {
    return override;
  }
  const cmd = process.platform === "win32" ? "where" : "which";
  const res = spawnSync(cmd, ["agy"], { encoding: "utf-8", windowsHide: true, timeout: 3000 });
  if (res.status === 0 && res.stdout.trim()) {
    const first = res.stdout.trim().split(/\r?\n/)[0]?.trim();
    if (first) {
      return first;
    }
  }
  const candidates: string[] = [];
  if (env.LOCALAPPDATA) {
    candidates.push(path.join(env.LOCALAPPDATA, "agy", "bin", "agy.exe"));
  }
  if (env.USERPROFILE) {
    candidates.push(path.join(env.USERPROFILE, ".agy", "bin", "agy.exe"));
  }
  candidates.push(
    path.join(os.homedir(), ".local", "bin", "agy"),
    "/opt/homebrew/bin/agy",
    "/usr/local/bin/agy",
  );
  for (const cand of candidates) {
    if (fs.existsSync(cand)) {
      return cand;
    }
  }
  return null;
}

export function resolveEffectiveProvider(
  requested: HandoffProvider | undefined,
  ctx: CordisContext,
  config: HandoffPluginConfig,
  probe: ProviderProbeEnv = {},
): { provider: "dsh" | "external" | "antigravity" | "none"; reason: string } {
  const desired = requested ?? config.provider ?? "auto";
  const env = probe.env ?? process.env;
  const llmReady = Boolean(getCtxLlm(ctx));
  const extKeyReady = hasExternalApiKey(env);
  const agyReady = probe.agyPath !== undefined ? Boolean(probe.agyPath) : Boolean(detectAgyCli(env));

  if (desired === "dsh") {
    return llmReady
      ? { provider: "dsh", reason: "explicit_dsh" }
      : { provider: "none", reason: "dsh_llm_unavailable" };
  }
  if (desired === "external") {
    return extKeyReady
      ? { provider: "external", reason: "explicit_external" }
      : { provider: "none", reason: "external_api_key_missing" };
  }
  if (desired === "antigravity") {
    return agyReady
      ? { provider: "antigravity", reason: "explicit_antigravity" }
      : { provider: "none", reason: "agy_cli_not_found" };
  }

  // Auto routing priority: ctx.llm ("dsh") -> external API key ("external") -> agy CLI ("antigravity")
  if (llmReady) {
    return { provider: "dsh", reason: "auto_ctx_llm" };
  }
  if (extKeyReady) {
    return { provider: "external", reason: "auto_external_key" };
  }
  if (agyReady) {
    return { provider: "antigravity", reason: "auto_agy_cli" };
  }
  return { provider: "none", reason: "no_distillation_provider_available" };
}

function registerToolOnContext(ctx: CordisContext, spec: CordisToolSpec): void {
  if (ctx.tools && typeof ctx.tools.register === "function") {
    ctx.tools.register(spec);
  } else if (typeof ctx.registerTool === "function") {
    ctx.registerTool(spec);
  }
}

export function apply(
  ctx: CordisContext,
  userConfig: Partial<HandoffPluginConfig> = {},
): HandoffPluginConfig {
  const config: HandoffPluginConfig = {
    ...DEFAULT_CONFIG,
    ...userConfig,
  };

  const log = typeof ctx.logger === "function" ? ctx.logger(name) : null;
  const jsonOutput = createJsonToolOutput();

  registerToolOnContext(ctx, {
    name: "handoff_status",
    description:
      "Return active dsh-session-handoff version, provider auto-routing status, and runtime limits.",
    parameters: {
      type: "object",
      properties: {},
      additionalProperties: false,
    },
    output: jsonOutput,
    execute: async () => {
      const resolved = resolveEffectiveProvider(undefined, ctx, config);
      return {
        ok: true,
        plugin: name,
        version,
        config,
        ctxLlmReady: Boolean(getCtxLlm(ctx)),
        externalKeyReady: hasExternalApiKey(),
        effectiveProvider: resolved.provider,
        routingReason: resolved.reason,
      };
    },
  });

  registerToolOnContext(ctx, {
    name: "handoff_preprocess",
    description:
      "Run deterministic Stage-1 noise stripping, atomic fact extraction, and UTF-8 byte-budget check in pure TypeScript (0 LLM / 0 Python).",
    parameters: {
      type: "object",
      properties: {
        sessions: {
          type: "array",
          items: {
            type: "object",
            properties: {
              name: { type: "string" },
              content: { type: "string" },
            },
            required: ["name", "content"],
          },
        },
        tailPassthroughBytes: { type: "integer", default: 28000 },
      },
      required: ["sessions"],
    },
    output: jsonOutput,
    execute: async (args) => {
      const rawSessions = Array.isArray(args.sessions) ? (args.sessions as SessionInput[]) : [];
      const tailBytes =
        typeof args.tailPassthroughBytes === "number" ? args.tailPassthroughBytes : 28_000;
      const result = preprocessSessions(rawSessions, tailBytes);
      return {
        ok: true,
        ...result,
      };
    },
  });

  registerToolOnContext(ctx, {
    name: "handoff_distill",
    description:
      "Distill ordered Markdown sessions into a <= maxBytes HANDOFF.md using 4-mode routing (dsh native ctx.llm -> external API -> agy CLI) and write companion *_stats.json.",
    parameters: {
      type: "object",
      properties: {
        inputs: { type: "array", items: { type: "string" }, minItems: 1 },
        sessions: {
          type: "array",
          items: {
            type: "object",
            properties: {
              name: { type: "string" },
              content: { type: "string" },
            },
            required: ["name", "content"],
          },
        },
        outputPath: { type: "string" },
        provider: { type: "string", enum: ["auto", "dsh", "external", "antigravity"] },
        llmProvider: { type: "string" },
        model: { type: "string" },
        maxBytes: { type: "integer", default: 15360 },
      },
    },
    output: jsonOutput,
    execute: async (args) => {
      const reqProvider =
        typeof args.provider === "string" ? (args.provider as HandoffProvider) : undefined;
      const maxBytes = typeof args.maxBytes === "number" ? args.maxBytes : config.maxBytes;
      const outputPath = typeof args.outputPath === "string" ? args.outputPath : "";
      const inputs = Array.isArray(args.inputs) ? args.inputs.map(String) : [];
      const inlineSessions = Array.isArray(args.sessions) ? (args.sessions as SessionInput[]) : [];
      const llmProvider =
        typeof args.llmProvider === "string" && args.llmProvider.trim()
          ? args.llmProvider.trim()
          : config.llmProvider;
      const model =
        typeof args.model === "string" && args.model.trim() ? args.model.trim() : config.model;

      const resolved = resolveEffectiveProvider(reqProvider, ctx, config);
      if (resolved.provider === "none") {
        return {
          ok: false,
          error:
            `No distillation provider available (${resolved.reason}). ` +
            "Mount Cordis ctx.llm, set DEEPSEEK_API_KEY/OPENAI_API_KEY, or install official `agy` CLI. " +
            "You can still run `handoff_preprocess` locally with zero external dependencies.",
          routingReason: resolved.reason,
        };
      }

      const activeLlm = getCtxLlm(ctx);
      if (resolved.provider === "dsh" && activeLlm) {
        const sessions: SessionInput[] =
          inlineSessions.length > 0
            ? inlineSessions
            : inputs.map((filePath) => ({
                name: path.basename(filePath),
                content: fs.readFileSync(filePath, "utf-8"),
              }));
        if (sessions.length === 0) {
          return { ok: false, error: "Either `sessions` or `inputs` must be a non-empty array." };
        }
        const nativeRes = await distillWithDshLlm(sessions, activeLlm, {
          outputPath: outputPath || undefined,
          maxBytes,
          llmProvider,
          model,
          autoWriteStats: config.autoWriteStats,
        });
        return { ...nativeRes, routingReason: resolved.reason };
      }

      if (inputs.length === 0 || !outputPath) {
        return {
          ok: false,
          error:
            `Provider '${resolved.provider}' uses the CLI bridge and requires non-empty 'inputs' file paths and 'outputPath'.`,
        };
      }

      const bridgeRes = runCliDistillBridge(
        {
          inputs,
          outputPath,
          provider: resolved.provider,
          maxBytes,
        },
        config,
      );
      return { ...bridgeRes, routingReason: resolved.reason };
    },
  });

  log?.info(
    `Loaded ${name} v${version} (provider=${config.provider}, ctx.llm=${Boolean(getCtxLlm(ctx))}, timeout=${config.timeoutSeconds}s)`,
  );
  return config;
}

export {
  defaultStatsPath,
  distillWithDshLlm,
  enforceUtf8ByteBudget,
  findMissingTailEntities,
  invokeDshLlm,
  isLlmServiceUsable,
  preprocessSessions,
  runCliDistillBridge,
};
export type {
  ContentBlock,
  CordisContext,
  CordisLlmService,
  CordisLogger,
  CordisToolSpec,
  DistillStats,
  DshStreamRequest,
  HandoffPluginConfig,
  HandoffProvider,
  PreprocessResult,
  SessionInput,
  ToolOutputDefinition,
} from "./types.js";
