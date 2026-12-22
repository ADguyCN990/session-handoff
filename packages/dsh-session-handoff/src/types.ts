/**
 * Core Cordis & Session Handoff type definitions for DeepSeek Harness (dsh).
 */

export type HandoffProvider = "auto" | "dsh" | "external" | "antigravity";

export interface HandoffPluginConfig {
  provider: HandoffProvider;
  maxBytes: number;
  timeoutSeconds: number;
  autoWriteStats: boolean;
  pythonCommand: string;
  projectRoot: string;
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

export interface LlmMessage {
  role: "system" | "user" | "assistant";
  content: string;
}

export interface LlmRequest {
  model?: string;
  system?: string;
  prompt?: string;
  messages: LlmMessage[];
  temperature?: number;
}

/**
 * Provider-neutral Cordis `ctx.llm` seam compatible with upstream DeepSeek Harness adapters
 * (`stream`, `complete`, `chat`, `generate`, `nativeCall`).
 */
export interface CordisLlmService {
  stream?: (req: LlmRequest) => AsyncIterable<unknown> | Promise<AsyncIterable<unknown>>;
  complete?: (req: LlmRequest) => Promise<unknown>;
  chat?: (req: LlmRequest) => Promise<unknown>;
  generate?: (req: LlmRequest) => Promise<unknown>;
  nativeCall?: (req: LlmRequest) => Promise<unknown>;
  listModels?: () => Promise<unknown[]>;
}

export interface CordisToolSpec {
  name: string;
  description: string;
  inputSchema: Record<string, unknown>;
  execute: (args: Record<string, unknown>) => Promise<Record<string, unknown>>;
}

export interface CordisLogger {
  info(message: string): void;
  warn(message: string): void;
  error(message: string): void;
}

export interface CordisContext {
  llm?: CordisLlmService;
  registerTool?: (tool: CordisToolSpec) => void;
  tools?: {
    register: (tool: CordisToolSpec) => void;
  };
  logger?: (name: string) => CordisLogger;
  on?: (event: string, listener: () => void) => void;
}
