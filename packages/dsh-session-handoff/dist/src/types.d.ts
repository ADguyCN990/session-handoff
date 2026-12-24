/**
 * Core Cordis & Session Handoff type definitions for DeepSeek Harness (dsh 0.3.0+).
 */
export type HandoffProvider = "auto" | "dsh" | "external" | "antigravity";
export interface HandoffPluginConfig {
    provider: HandoffProvider;
    maxBytes: number;
    timeoutSeconds: number;
    autoWriteStats: boolean;
    pythonCommand: string;
    projectRoot: string;
    /** DSH `ctx.llm.stream` provider ID (e.g. "deepseek-official"). Auto-discovered if omitted. */
    llmProvider?: string;
    /** DSH `ctx.llm.stream` model ID (e.g. "deepseek-chat" / "deepseek-v4-flash"). Auto-discovered if omitted. */
    model?: string;
    exportDir?: string;
}
export interface SessionInput {
    name: string;
    content: string;
}
export interface PreprocessResult {
    cleanedSessions: SessionInput[];
    atomicFacts: string[];
    tailEntities: string[];
    tailPassthroughText: string;
    totalInputBytes: number;
    cleanedBytes: number;
}
export interface DistillStats {
    ok: boolean;
    inputBytes: number;
    outputBytes: number;
    compressionRatio: number;
    elapsedSec: number;
    apiCalls: number;
    promptTokens: number;
    completionTokens: number;
    provider: string;
    missingTailEntities?: string[];
    fallbackReason?: string | null;
}
export interface ContentBlock {
    type: "text";
    text: string;
}
export interface LlmMessage {
    role: "system" | "user" | "assistant";
    content: string | ContentBlock[];
}
export interface DshStreamRequest {
    provider: string;
    model: string;
    system?: string;
    messages: Array<{
        role: "user" | "assistant" | "system";
        content: ContentBlock[];
    }>;
    temperature?: number;
}
export interface LlmRequest {
    provider?: string;
    model?: string;
    system?: string;
    prompt?: string;
    messages: LlmMessage[];
    temperature?: number;
}
/**
 * Provider-neutral Cordis `ctx.llm` seam compatible with DSH 0.3.0-rc.2+
 * (`stream({ provider, model, messages })`) as well as adapter methods
 * (`complete`, `chat`, `generate`, `nativeCall`).
 */
export interface CordisLlmService {
    stream?: (req: DshStreamRequest) => AsyncIterable<unknown> | Promise<AsyncIterable<unknown>>;
    complete?: (req: LlmRequest) => Promise<unknown>;
    chat?: (req: LlmRequest) => Promise<unknown>;
    generate?: (req: LlmRequest) => Promise<unknown>;
    nativeCall?: (req: LlmRequest) => Promise<unknown>;
    listProviders?: () => Promise<unknown[]> | unknown[];
    listModels?: (provider?: string) => Promise<unknown[]> | unknown[];
    defaultProvider?: string;
    defaultModel?: string;
}
export interface ToolOutputDefinition {
    readonly schema: Record<string, unknown>;
    render: (args: unknown, value: unknown) => ContentBlock[];
}
/**
 * DSH 0.3.0-rc.2+ `assertToolDefinition`-compliant tool spec.
 */
export interface CordisToolSpec {
    name: string;
    description: string;
    parameters: Record<string, unknown>;
    output: ToolOutputDefinition;
    execute: (args: Record<string, unknown>) => Promise<Record<string, unknown>>;
}
export interface CordisLogger {
    info(message: string): void;
    warn(message: string): void;
    error(message: string): void;
}
export interface CordisContext {
    llm?: CordisLlmService;
    get?: (name: string) => unknown;
    registerTool?: (tool: CordisToolSpec) => void;
    tools?: {
        register: (tool: CordisToolSpec) => void;
    };
    logger?: (name: string) => CordisLogger;
    on?: (event: string, listener: () => void) => void;
}
