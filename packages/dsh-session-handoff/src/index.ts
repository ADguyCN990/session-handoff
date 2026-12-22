/**
 * DeepSeek Harness (dsh) / Cordis plugin entry point for Session Handoff (v0.2.2).
 */

import { runCliDistillBridge } from "./bridge.js";
import { defaultStatsPath, enforceUtf8ByteBudget, preprocessSessions } from "./preprocess.js";
import type {
  CordisContext,
  CordisToolSpec,
  HandoffPluginConfig,
  SessionInput,
} from "./types.js";

export const name = "session-handoff";
export const version = "0.2.2";
export const reusable = false;

export const DEFAULT_CONFIG: HandoffPluginConfig = {
  provider: "external",
  maxBytes: 15_360,
  timeoutSeconds: 600,
  autoWriteStats: true,
  pythonCommand: "uv",
  projectRoot: "../..",
};

function registerToolOnContext(ctx: CordisContext, spec: CordisToolSpec): void {
  if (typeof ctx.registerTool === "function") {
    ctx.registerTool(spec);
  } else if (ctx.tools && typeof ctx.tools.register === "function") {
    ctx.tools.register(spec);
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

  registerToolOnContext(ctx, {
    name: "handoff_status",
    description: "Return active dsh-session-handoff plugin configuration and runtime limits.",
    inputSchema: { type: "object", properties: {} },
    execute: async () => ({
      ok: true,
      plugin: name,
      version,
      config,
    }),
  });

  registerToolOnContext(ctx, {
    name: "handoff_preprocess",
    description:
      "Run deterministic Stage-1 noise stripping, atomic fact extraction, and UTF-8 byte-budget check in pure TypeScript.",
    inputSchema: {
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
      "Distill ordered Markdown transcript files into a <= maxBytes HANDOFF.md via the Session Handoff CLI bridge and write companion *_stats.json.",
    inputSchema: {
      type: "object",
      properties: {
        inputs: { type: "array", items: { type: "string" }, minItems: 1 },
        outputPath: { type: "string" },
        provider: { type: "string", enum: ["auto", "antigravity", "external"] },
        maxBytes: { type: "integer", default: 15360 },
      },
      required: ["inputs", "outputPath"],
    },
    execute: async (args) => {
      const inputs = Array.isArray(args.inputs) ? args.inputs.map(String) : [];
      const outputPath = String(args.outputPath ?? "");
      if (inputs.length === 0 || !outputPath) {
        return { ok: false, error: "inputs (non-empty array) and outputPath are required." };
      }
      const res = runCliDistillBridge(
        {
          inputs,
          outputPath,
          provider: typeof args.provider === "string" ? args.provider : undefined,
          maxBytes: typeof args.maxBytes === "number" ? args.maxBytes : undefined,
        },
        config,
      );
      return { ...res };
    },
  });

  log?.info(`Loaded ${name} v${version} (provider=${config.provider}, timeout=${config.timeoutSeconds}s)`);
  return config;
}

export { defaultStatsPath, enforceUtf8ByteBudget, preprocessSessions, runCliDistillBridge };
export type {
  CordisContext,
  CordisLogger,
  CordisToolSpec,
  DistillStats,
  HandoffPluginConfig,
  HandoffProvider,
  PreprocessResult,
  SessionInput,
} from "./types.js";
