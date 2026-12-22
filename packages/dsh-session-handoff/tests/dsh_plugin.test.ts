import * as assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  apply,
  defaultStatsPath,
  enforceUtf8ByteBudget,
  name,
  preprocessSessions,
  version,
  type CordisToolSpec,
} from "../src/index.js";

describe("dsh-session-handoff Cordis plugin", () => {
  it("exports plugin metadata and registers tools on Cordis context", async () => {
    assert.equal(name, "session-handoff");
    assert.equal(version, "0.2.2");

    const registered: CordisToolSpec[] = [];
    const cfg = apply(
      {
        registerTool(tool) {
          registered.push(tool);
        },
      },
      { timeoutSeconds: 600, maxBytes: 15_360 },
    );

    assert.equal(cfg.timeoutSeconds, 600);
    assert.deepEqual(
      registered.map((t) => t.name).sort(),
      ["handoff_distill", "handoff_preprocess", "handoff_status"],
    );

    const statusTool = registered.find((t) => t.name === "handoff_status");
    assert.ok(statusTool);
    const status = await statusTool.execute({});
    assert.equal(status.ok, true);
    assert.equal(status.version, "0.2.2");
  });

  it("strips harness noise and extracts atomic facts + tail anchors", () => {
    const res = preprocessSessions([
      {
        name: "gen1.md",
        content:
          "<ADDITIONAL_METADATA>ts</ADDITIONAL_METADATA>\n<SYSTEM_MESSAGE>hook</SYSTEM_MESSAGE>\n" +
          "Set AURORA_ENGINE=sqlite_wal on 127.0.0.1:19840 and fix src/aurora/checkpoint_writer.py#L88-L109.",
      },
    ]);

    assert.equal(res.cleanedSessions.length, 1);
    assert.ok(!res.cleanedSessions[0].content.includes("<ADDITIONAL_METADATA>"));
    assert.ok(!res.cleanedSessions[0].content.includes("<SYSTEM_MESSAGE>"));
    assert.ok(res.atomicFacts.includes("AURORA_ENGINE=sqlite_wal"));
    assert.ok(res.atomicFacts.includes("127.0.0.1:19840"));
    assert.ok(res.tailEntities.includes("src/aurora/checkpoint_writer.py#L88-L109"));
  });

  it("enforces UTF-8 byte ceiling cleanly on CJK text and derives *_stats.json", () => {
    const cjk = "架构演进记录：中文多字节字符测试。".repeat(200);
    const trimmed = enforceUtf8ByteBudget(cjk, 512);
    assert.ok(Buffer.byteLength(trimmed, "utf-8") <= 512);
    assert.match(defaultStatsPath("/tmp/20261222_HANDOFF.md"), /20261222_HANDOFF_stats\.json$/);
  });
});
