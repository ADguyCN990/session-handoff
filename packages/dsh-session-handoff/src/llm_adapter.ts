/**
 * Pure TypeScript native `ctx.llm` adapter & zero-Python distillation pipeline for DeepSeek Harness (dsh).
 * Compatible with upstream Cordis `ctx.llm` signatures: `complete`, `chat`, `generate`, `nativeCall`, `stream`.
 */

import * as fs from "node:fs";
import * as path from "node:path";
import { defaultStatsPath, enforceUtf8ByteBudget, preprocessSessions } from "./preprocess.js";
import type {
  CordisLlmService,
  DistillStats,
  LlmRequest,
  SessionInput,
} from "./types.js";

export interface LlmInvocationResult {
  text: string;
  promptTokens: number;
  completionTokens: number;
}

export interface DshNativeDistillOptions {
  outputPath?: string;
  statsPath?: string;
  maxBytes?: number;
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

const DSH_REDUCE_SYSTEM_PROMPT = [
  "You are an expert software engineering session handoff distiller.",
  "Synthesize the chronologically ordered sessions into a compact, conflict-free HANDOFF.md.",
  "Apply strict Later-Wins conflict arbitration: newer decisions overturn older ones, explicitly tombstone superseded approaches and physically deleted files, preserve rejected candidates' hard operational limits, and retain every critical Tail Pass-Through entity (file#L anchors, ports, commit SHAs, env vars) verbatim.",
  "Output ONLY clean Markdown.",
].join("\n");

export function isLlmServiceUsable(llm: CordisLlmService | undefined): llm is CordisLlmService {
  if (!llm || typeof llm !== "object") {
    return false;
  }
  return (
    typeof llm.complete === "function" ||
    typeof llm.chat === "function" ||
    typeof llm.generate === "function" ||
    typeof llm.nativeCall === "function" ||
    typeof llm.stream === "function"
  );
}

function extractUsage(obj: Record<string, unknown>): { promptTokens: number; completionTokens: number } {
  const usage = (obj.usage && typeof obj.usage === "object"
    ? (obj.usage as Record<string, unknown>)
    : obj) as Record<string, unknown>;
  const p = Number(usage.prompt_tokens ?? usage.input_tokens ?? usage.promptTokens ?? 0);
  const c = Number(usage.completion_tokens ?? usage.output_tokens ?? usage.completionTokens ?? 0);
  return {
    promptTokens: Number.isFinite(p) ? p : 0,
    completionTokens: Number.isFinite(c) ? c : 0,
  };
}

function extractTextFromResponse(raw: unknown): LlmInvocationResult {
  if (typeof raw === "string") {
    return { text: raw.trim(), promptTokens: 0, completionTokens: 0 };
  }
  if (!raw || typeof raw !== "object") {
    return { text: "", promptTokens: 0, completionTokens: 0 };
  }
  const obj = raw as Record<string, unknown>;
  const { promptTokens, completionTokens } = extractUsage(obj);

  if (typeof obj.text === "string") {
    return { text: obj.text.trim(), promptTokens, completionTokens };
  }
  if (typeof obj.content === "string") {
    return { text: obj.content.trim(), promptTokens, completionTokens };
  }
  if (typeof obj.response === "string") {
    return { text: obj.response.trim(), promptTokens, completionTokens };
  }
  if (obj.message && typeof obj.message === "object") {
    const msg = obj.message as Record<string, unknown>;
    if (typeof msg.content === "string") {
      return { text: msg.content.trim(), promptTokens, completionTokens };
    }
  }
  if (Array.isArray(obj.choices) && obj.choices.length > 0) {
    const first = obj.choices[0] as Record<string, unknown>;
    if (first && typeof first === "object") {
      if (first.message && typeof first.message === "object") {
        const content = (first.message as Record<string, unknown>).content;
        if (typeof content === "string") {
          return { text: content.trim(), promptTokens, completionTokens };
        }
      }
      if (typeof first.text === "string") {
        return { text: first.text.trim(), promptTokens, completionTokens };
      }
    }
  }
  return { text: "", promptTokens, completionTokens };
}

function extractDeltaFromChunk(chunk: unknown): {
  delta: string;
  promptTokens: number;
  completionTokens: number;
} {
  if (typeof chunk === "string") {
    return { delta: chunk, promptTokens: 0, completionTokens: 0 };
  }
  if (!chunk || typeof chunk !== "object") {
    return { delta: "", promptTokens: 0, completionTokens: 0 };
  }
  const obj = chunk as Record<string, unknown>;
  const usage = extractUsage(obj);

  if (typeof obj.delta === "string") {
    return { delta: obj.delta, ...usage };
  }
  if (typeof obj.text === "string") {
    return { delta: obj.text, ...usage };
  }
  if (typeof obj.content === "string") {
    return { delta: obj.content, ...usage };
  }
  if (Array.isArray(obj.choices) && obj.choices.length > 0) {
    const first = obj.choices[0] as Record<string, unknown>;
    if (first?.delta && typeof first.delta === "object") {
      const c = (first.delta as Record<string, unknown>).content;
      if (typeof c === "string") {
        return { delta: c, ...usage };
      }
    }
  }
  return { delta: "", ...usage };
}

export async function invokeDshLlm(
  llm: CordisLlmService,
  systemPrompt: string,
  userPrompt: string,
  model?: string,
): Promise<LlmInvocationResult> {
  const req: LlmRequest = {
    model,
    system: systemPrompt,
    prompt: userPrompt,
    messages: [
      { role: "system", content: systemPrompt },
      { role: "user", content: userPrompt },
    ],
    temperature: 0.2,
  };

  if (typeof llm.complete === "function") {
    return extractTextFromResponse(await llm.complete(req));
  }
  if (typeof llm.chat === "function") {
    return extractTextFromResponse(await llm.chat(req));
  }
  if (typeof llm.generate === "function") {
    return extractTextFromResponse(await llm.generate(req));
  }
  if (typeof llm.nativeCall === "function") {
    return extractTextFromResponse(await llm.nativeCall(req));
  }
  if (typeof llm.stream === "function") {
    const iterable = await llm.stream(req);
    let text = "";
    let promptTokens = 0;
    let completionTokens = 0;
    for await (const chunk of iterable) {
      const part = extractDeltaFromChunk(chunk);
      text += part.delta;
      if (part.promptTokens > 0) {
        promptTokens = part.promptTokens;
      }
      if (part.completionTokens > 0) {
        completionTokens = part.completionTokens;
      }
    }
    return { text: text.trim(), promptTokens, completionTokens };
  }

  throw new Error("Cordis ctx.llm does not expose a supported invocation method.");
}

export function findMissingTailEntities(markdown: string, tailEntities: readonly string[]): string[] {
  return tailEntities.filter((entity) => !markdown.includes(entity));
}

export async function distillWithDshLlm(
  sessions: readonly SessionInput[],
  llm: CordisLlmService,
  options: DshNativeDistillOptions = {},
): Promise<DshNativeDistillResult> {
  const t0 = Date.now();
  const maxBytes = options.maxBytes ?? 15_360;
  const s1 = preprocessSessions(sessions, 28_000);

  const historyText = s1.cleanedSessions
    .map((s, idx) => `### [Session #${idx + 1}] (${s.name})\n\n${s.content}`)
    .join("\n\n---\n\n");

  const userPrompt = [
    `Hard UTF-8 byte budget: <= ${maxBytes} bytes.`,
    "",
    "## Deterministic Atomic Fact Ledger",
    s1.atomicFacts.length > 0 ? s1.atomicFacts.map((f) => `- \`${f}\``).join("\n") : "- (none)",
    "",
    "## Chronological Sessions (Cleaned)",
    historyText,
    "",
    "## Tail Pass-Through Zone (Latest Turns - Highest Priority)",
    s1.tailPassthroughText,
  ].join("\n");

  let apiCalls = 0;
  let promptTokens = 0;
  let completionTokens = 0;

  const first = await invokeDshLlm(llm, DSH_REDUCE_SYSTEM_PROMPT, userPrompt, options.model);
  apiCalls += 1;
  promptTokens += first.promptTokens;
  completionTokens += first.completionTokens;

  let draft = first.text;
  const missingBefore = findMissingTailEntities(draft, s1.tailEntities);
  if (missingBefore.length > 0) {
    const supplementPrompt = [
      "The following critical Tail Pass-Through entities were omitted from the handoff draft:",
      missingBefore.map((e) => `- \`${e}\``).join("\n"),
      "",
      "Return ONLY a concise Markdown appendix bullet list preserving these exact entities based on the tail context:",
      s1.tailPassthroughText,
    ].join("\n");
    const sup = await invokeDshLlm(llm, DSH_REDUCE_SYSTEM_PROMPT, supplementPrompt, options.model);
    apiCalls += 1;
    promptTokens += sup.promptTokens;
    completionTokens += sup.completionTokens;
    if (sup.text) {
      draft = `${draft}\n\n## Verified Tail Provenance Appendix\n${sup.text}`;
    }
  }

  const finalMd = enforceUtf8ByteBudget(draft, maxBytes);
  const missingAfter = findMissingTailEntities(finalMd, s1.tailEntities);
  const outputBytes = Buffer.byteLength(finalMd, "utf-8");
  const elapsedSec = Number(((Date.now() - t0) / 1000).toFixed(3));
  const compressionRatio =
    s1.totalInputBytes > 0 ? Number((outputBytes / s1.totalInputBytes).toFixed(4)) : 0;

  const stats: DistillStats = {
    ok: true,
    inputBytes: s1.totalInputBytes,
    outputBytes,
    compressionRatio,
    elapsedSec,
    apiCalls,
    promptTokens,
    completionTokens,
    provider: "dsh",
    missingTailEntities: missingAfter,
    fallbackReason: null,
  };

  let writtenStatsPath: string | undefined;
  if (options.outputPath) {
    fs.mkdirSync(path.dirname(options.outputPath), { recursive: true });
    fs.writeFileSync(options.outputPath, finalMd, "utf-8");
    if (options.autoWriteStats !== false || options.statsPath) {
      writtenStatsPath = options.statsPath || defaultStatsPath(options.outputPath);
      fs.mkdirSync(path.dirname(writtenStatsPath), { recursive: true });
      fs.writeFileSync(writtenStatsPath, JSON.stringify(stats, null, 2) + "\n", "utf-8");
    }
  }

  return {
    ok: true,
    provider: "dsh",
    handoffMarkdown: finalMd,
    outputPath: options.outputPath,
    statsPath: writtenStatsPath,
    stats,
  };
}
