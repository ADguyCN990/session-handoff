/**
 * Pure TypeScript Stage-1 deterministic preprocessor & UTF-8 byte-budget guard.
 * Mirrors the Python Route B preprocessing invariants for DeepSeek Harness (dsh).
 */
import * as path from "node:path";
const NOISE_TAG_PATTERNS = [
    /<ADDITIONAL_METADATA>[\s\S]*?<\/ADDITIONAL_METADATA>/gi,
    /<SYSTEM_MESSAGE>[\s\S]*?<\/SYSTEM_MESSAGE>/gi,
];
const FILE_ANCHOR_RE = /\b[\w./-]+\.(?:py|ts|tsx|js|jsx|go|rs|md|json|ya?ml)#L\d+(?:-L?\d+)?\b/g;
const HOST_PORT_RE = /\b(?:127\.0\.0\.1|localhost|\d{1,3}(?:\.\d{1,3}){3}):\d{2,5}\b/g;
const ENV_ASSIGN_RE = /\b[A-Z][A-Z0-9_]{3,}=[^\s`"',;)]+/g;
export function stripHarnessNoise(raw) {
    let out = raw;
    for (const rx of NOISE_TAG_PATTERNS) {
        out = out.replace(rx, "");
    }
    return out.replace(/\n{3,}/g, "\n\n").trim();
}
export function extractEntities(text) {
    const found = new Set();
    for (const rx of [FILE_ANCHOR_RE, HOST_PORT_RE, ENV_ASSIGN_RE]) {
        const matches = text.match(rx);
        if (matches) {
            for (const m of matches) {
                found.add(m);
            }
        }
    }
    return Array.from(found).sort();
}
export function preprocessSessions(sessions, tailPassthroughBytes = 28_000) {
    let totalInputBytes = 0;
    let cleanedBytes = 0;
    const cleanedSessions = [];
    const allFacts = new Set();
    for (const s of sessions) {
        totalInputBytes += Buffer.byteLength(s.content, "utf-8");
        const cleaned = stripHarnessNoise(s.content);
        cleanedBytes += Buffer.byteLength(cleaned, "utf-8");
        cleanedSessions.push({ name: s.name, content: cleaned });
        for (const fact of extractEntities(cleaned)) {
            allFacts.add(fact);
        }
    }
    const lastSession = cleanedSessions.length > 0 ? cleanedSessions[cleanedSessions.length - 1] : null;
    const tailPassthroughText = lastSession
        ? enforceUtf8ByteBudget(lastSession.content, tailPassthroughBytes, /* fromEnd */ true)
        : "";
    const tailEntities = extractEntities(tailPassthroughText);
    return {
        cleanedSessions,
        atomicFacts: Array.from(allFacts).sort(),
        tailEntities,
        tailPassthroughText,
        totalInputBytes,
        cleanedBytes,
    };
}
export function enforceUtf8ByteBudget(text, maxBytes, fromEnd = false) {
    if (maxBytes <= 0) {
        return "";
    }
    if (Buffer.byteLength(text, "utf-8") <= maxBytes) {
        return text;
    }
    const notice = "\n\n[Truncated to enforce UTF-8 byte budget]\n";
    const noticeBytes = Buffer.byteLength(notice, "utf-8");
    const target = Math.max(0, maxBytes - (fromEnd ? 0 : noticeBytes));
    if (fromEnd) {
        // Keep the last `target` UTF-8 bytes safely on code-point boundaries
        let acc = "";
        let used = 0;
        const chars = Array.from(text);
        for (let i = chars.length - 1; i >= 0; i -= 1) {
            const ch = chars[i];
            const b = Buffer.byteLength(ch, "utf-8");
            if (used + b > target) {
                break;
            }
            acc = ch + acc;
            used += b;
        }
        return acc;
    }
    let acc = "";
    let used = 0;
    for (const ch of Array.from(text)) {
        const b = Buffer.byteLength(ch, "utf-8");
        if (used + b > target) {
            break;
        }
        acc += ch;
        used += b;
    }
    return acc + notice;
}
export function defaultStatsPath(outputPath) {
    const dir = path.dirname(outputPath);
    const ext = path.extname(outputPath);
    const stem = path.basename(outputPath, ext);
    return path.join(dir, `${stem}_stats.json`);
}
