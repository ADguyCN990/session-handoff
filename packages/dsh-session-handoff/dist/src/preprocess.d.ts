/**
 * Pure TypeScript Stage-1 deterministic preprocessor & UTF-8 byte-budget guard.
 * Mirrors the Python Route B preprocessing invariants for DeepSeek Harness (dsh).
 */
import type { PreprocessResult, SessionInput } from "./types.js";
export declare function stripHarnessNoise(raw: string): string;
export declare function extractEntities(text: string): string[];
export declare function preprocessSessions(sessions: readonly SessionInput[], tailPassthroughBytes?: number): PreprocessResult;
export declare function enforceUtf8ByteBudget(text: string, maxBytes: number, fromEnd?: boolean): string;
export declare function defaultStatsPath(outputPath: string): string;
