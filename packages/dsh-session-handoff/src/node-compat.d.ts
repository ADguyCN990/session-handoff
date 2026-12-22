/**
 * Minimal ambient declarations for Node built-in modules used by dsh-session-handoff.
 * Keeps `tsc --noEmit` and `tsc` self-contained without requiring external @types/node downloads.
 */
declare module "node:fs" {
  export function existsSync(path: string): boolean;
  export function mkdirSync(path: string, options?: { recursive?: boolean }): void;
  export function mkdtempSync(prefix: string): string;
  export function rmSync(path: string, options?: { recursive?: boolean; force?: boolean }): void;
  export function readFileSync(path: string, encoding: "utf-8"): string;
  export function writeFileSync(path: string, data: string, encoding: "utf-8"): void;
}

declare module "node:os" {
  export function homedir(): string;
  export function tmpdir(): string;
}

declare module "node:path" {
  export function dirname(p: string): string;
  export function basename(p: string, suffix?: string): string;
  export function extname(p: string): string;
  export function join(...paths: string[]): string;
  export function resolve(...paths: string[]): string;
}

declare module "node:child_process" {
  export interface SpawnSyncOptions {
    cwd?: string;
    encoding?: "utf-8";
    timeout?: number;
    windowsHide?: boolean;
  }
  export interface SpawnSyncReturns {
    status: number | null;
    stdout: string;
    stderr: string;
    error?: Error;
  }
  export function spawnSync(
    command: string,
    args: readonly string[],
    options?: SpawnSyncOptions,
  ): SpawnSyncReturns;
}

declare module "node:test" {
  export function describe(name: string, fn: () => void): void;
  export function it(name: string, fn: () => void | Promise<void>): void;
}

declare module "node:assert/strict" {
  export function equal<T>(actual: unknown, expected: T, message?: string): void;
  export function ok(value: unknown, message?: string): asserts value;
  export function deepEqual(actual: unknown, expected: unknown, message?: string): void;
  export function match(str: string, regex: RegExp, message?: string): void;
}

declare const process: {
  env: Record<string, string | undefined>;
  platform: string;
};

declare const Buffer: {
  byteLength(input: string, encoding?: "utf8" | "utf-8"): number;
  from(input: string, encoding?: "utf8" | "utf-8"): {
    length: number;
    subarray(start?: number, end?: number): { toString(encoding?: "utf8" | "utf-8"): string };
  };
};
