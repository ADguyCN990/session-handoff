/**
 * Bridge runner invoking the Python `session-handoff distill` CLI with 600s timeout
 * and automatic companion `*_stats.json` persistence.
 */
import type { DistillStats, HandoffPluginConfig } from "./types.js";
export interface BridgeDistillRequest {
    inputs: string[];
    outputPath: string;
    statsPath?: string;
    provider?: string;
    maxBytes?: number;
}
export interface BridgeDistillResponse {
    ok: boolean;
    outputPath: string;
    statsPath: string;
    stats?: DistillStats;
    error?: string;
}
export declare function runCliDistillBridge(req: BridgeDistillRequest, config: HandoffPluginConfig): BridgeDistillResponse;
