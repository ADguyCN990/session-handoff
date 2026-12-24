/**
 * Pure TypeScript native `ctx.llm` adapter & zero-Python distillation pipeline for DeepSeek Harness (dsh 0.3.0+).
 *
 * Primary path: DSH 0.3.0-rc.2+ `ctx.llm.stream({ provider, model, system, messages })` with ContentBlock[] messages
 * and `text-delta` / `usage` / `finish` chunk handling.
 * Fallback path: custom adapters exposing `complete`, `chat`, `generate`, or `nativeCall`.
 */
import type { CordisLlmService, DistillStats, SessionInput } from "./types.js";
export interface LlmInvocationResult {
    text: string;
    promptTokens: number;
    completionTokens: number;
}
export interface DshNativeDistillOptions {
    outputPath?: string;
    statsPath?: string;
    maxBytes?: number;
    llmProvider?: string;
    model?: string;
    autoWriteStats?: boolean;
}
export interface DshNativeDistillResult {
    ok: boolean;
    provider: "dsh";
    handoffMarkdown: string;
    outputPath?: string;
    statsPath?: string;
    stats: DistillStats;
}
export declare function isLlmServiceUsable(llm: CordisLlmService | undefined): llm is CordisLlmService;
export declare function invokeDshLlm(llm: CordisLlmService, systemPrompt: string, userPrompt: string, model?: string, llmProvider?: string): Promise<LlmInvocationResult>;
export declare function findMissingTailEntities(markdown: string, tailEntities: readonly string[]): string[];
export declare function distillWithDshLlm(sessions: readonly SessionInput[], llm: CordisLlmService, options?: DshNativeDistillOptions): Promise<DshNativeDistillResult>;
