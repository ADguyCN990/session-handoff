/**
 * Core Cordis & Session Handoff type definitions for DeepSeek Harness (dsh).
 */

export type HandoffProvider = "auto" | "antigravity" | "external";

export interface HandoffPluginConfig {
  provider: HandoffProvider;
  maxBytes: number;
  timeoutSeconds: number;
  autoWriteStats: boolean;
  pythonCommand: string;
  projectRoot: string;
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
  registerTool?: (tool: CordisToolSpec) => void;
  tools?: {
    register: (tool: CordisToolSpec) => void;
  };
  logger?: (name: string) => CordisLogger;
  on?: (event: string, listener: () => void) => void;
}
