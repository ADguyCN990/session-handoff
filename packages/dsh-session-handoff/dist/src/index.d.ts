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
import { runCliDistillBridge } from "./bridge.js";
import { distillWithDshLlm, findMissingTailEntities, invokeDshLlm, isLlmServiceUsable } from "./llm_adapter.js";
import { defaultStatsPath, enforceUtf8ByteBudget, preprocessSessions } from "./preprocess.js";
import type { CordisContext, HandoffPluginConfig, HandoffProvider } from "./types.js";
export declare const name = "session-handoff";
export declare const version = "0.2.3";
export declare const reusable = false;
export declare const inject: readonly ["tools"];
export declare function getCtxLlm(ctx: CordisContext): import("./types.js").CordisLlmService | undefined;
export declare const DEFAULT_CONFIG: HandoffPluginConfig;
export interface ProviderProbeEnv {
    env?: Record<string, string | undefined>;
    agyPath?: string | null;
}
export declare function hasExternalApiKey(env?: Record<string, string | undefined>): boolean;
export declare function detectAgyCli(env?: Record<string, string | undefined>): string | null;
export declare function resolveEffectiveProvider(requested: HandoffProvider | undefined, ctx: CordisContext, config: HandoffPluginConfig, probe?: ProviderProbeEnv): {
    provider: "dsh" | "external" | "antigravity" | "none";
    reason: string;
};
export declare function apply(ctx: CordisContext, userConfig?: Partial<HandoffPluginConfig>): HandoffPluginConfig;
export { defaultStatsPath, distillWithDshLlm, enforceUtf8ByteBudget, findMissingTailEntities, invokeDshLlm, isLlmServiceUsable, preprocessSessions, runCliDistillBridge, };
export type { ContentBlock, CordisContext, CordisLlmService, CordisLogger, CordisToolSpec, DistillStats, DshStreamRequest, HandoffPluginConfig, HandoffProvider, PreprocessResult, SessionInput, ToolOutputDefinition, } from "./types.js";
