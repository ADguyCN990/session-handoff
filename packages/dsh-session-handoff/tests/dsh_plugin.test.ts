import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { describe, it } from "node:test";
import {
  apply,
  DEFAULT_CONFIG,
  defaultStatsPath,
  enforceUtf8ByteBudget,
  inject,
  name,
  preprocessSessions,
  resolveEffectiveProvider,
  version,
  type CordisToolSpec,
} from "../src/index.js";

describe("dsh-session-handoff v0.2.3 Cordis plugin", () => {
  it("exports metadata, optional Cordis inject, and aligned dsh.bundle manifest", async () => {
    assert.equal(name, "session-handoff");
    assert.equal(version, "0.2.3");
    assert.deepEqual(inject, { optional: ["llm", "tools"] });

    const pkgPath = path.resolve("package.json");
    const pkg = JSON.parse(fs.readFileSync(pkgPath, "utf-8")) as {
      version: string;
      dsh: { bundle: { patch: string } };
    };
    assert.equal(pkg.version, "0.2.3");
    assert.equal(pkg.dsh.bundle.patch, "./cordis.patch.yml");

    const registered: CordisToolSpec[] = [];
    const cfg = apply({
      registerTool(tool) {
        registered.push(tool);
      },
    });
    assert.equal(cfg.provider, "auto");
    assert.deepEqual(
      registered.map((t) => t.name).sort(),
      ["handoff_distill", "handoff_preprocess", "handoff_status"],
    );
  });

  it("routes auto provider in exact priority: ctx.llm (dsh) -> external key -> agy CLI -> none", () => {
    const fakeLlm = { complete: async () => "ok" };

    // 1. ctx.llm present -> dsh
    assert.equal(
      resolveEffectiveProvider("auto", { llm: fakeLlm }, DEFAULT_CONFIG, {
        env: { DEEPSEEK_API_KEY: "sk-test" },
        agyPath: "/usr/bin/agy",
      }).provider,
      "dsh",
    );

    // 2. No ctx.llm, external key present -> external
    assert.equal(
      resolveEffectiveProvider("auto", {}, DEFAULT_CONFIG, {
        env: { DEEPSEEK_API_KEY: "sk-test" },
        agyPath: "/usr/bin/agy",
      }).provider,
      "external",
    );

    // 3. No ctx.llm, no external key, agy present -> antigravity
    assert.equal(
      resolveEffectiveProvider("auto", {}, DEFAULT_CONFIG, {
        env: {},
        agyPath: "/usr/bin/agy",
      }).provider,
      "antigravity",
    );

    // 4. None available -> none (graceful guidance)
    assert.equal(
      resolveEffectiveProvider("auto", {}, DEFAULT_CONFIG, {
        env: {},
        agyPath: null,
      }).provider,
      "none",
    );
  });

  it("distills natively via ctx.llm.complete (0 Python) and writes HANDOFF.md + *_stats.json", async () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "dsh-handoff-complete-"));
    try {
      const outPath = path.join(tmpDir, "20261222_HANDOFF.md");
      const registered: CordisToolSpec[] = [];
      apply({
        llm: {
          async complete() {
            return {
              content:
                "# Session Handoff\n\n" +
                "- Active engine: `AURORA_ENGINE=sqlite_wal`\n" +
                "- Endpoint: `127.0.0.1:19840`\n" +
                "- Unfixed anchor: `src/aurora/checkpoint_writer.py#L88-L109`\n",
              usage: { prompt_tokens: 320, completion_tokens: 95 },
            };
          },
        },
        tools: {
          register(tool) {
            registered.push(tool);
          },
        },
      });

      const distillTool = registered.find((t) => t.name === "handoff_distill");
      assert.ok(distillTool);
      const res = await distillTool.execute({
        sessions: [
          {
            name: "gen3.md",
            content:
              "<ADDITIONAL_METADATA>ts</ADDITIONAL_METADATA>\n" +
              "Active: AURORA_ENGINE=sqlite_wal on 127.0.0.1:19840. Fix src/aurora/checkpoint_writer.py#L88-L109.",
          },
        ],
        outputPath: outPath,
        maxBytes: 15360,
      });

      assert.equal(res.ok, true);
      assert.equal(res.provider, "dsh");
      assert.ok(fs.existsSync(outPath));
      const expectedStats = defaultStatsPath(outPath);
      assert.ok(fs.existsSync(expectedStats));
      const stats = JSON.parse(fs.readFileSync(expectedStats, "utf-8")) as {
        provider: string;
        apiCalls: number;
        promptTokens: number;
        completionTokens: number;
        outputBytes: number;
      };
      assert.equal(stats.provider, "dsh");
      assert.equal(stats.apiCalls, 1);
      assert.equal(stats.promptTokens, 320);
      assert.equal(stats.completionTokens, 95);
      assert.ok(stats.outputBytes <= 15360);
    } finally {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });

  it("supports Cordis ctx.llm.stream() AsyncIterable signature natively", async () => {
    const registered: CordisToolSpec[] = [];
    apply({
      llm: {
        async *stream() {
          yield { delta: "# Session Handoff\n" };
          yield { delta: "- Port `127.0.0.1:19840` active\n" };
          yield { delta: "- Fix `src/aurora/checkpoint_writer.py#L88-L109`", usage: { input_tokens: 150, output_tokens: 40 } };
        },
      },
      registerTool(tool) {
        registered.push(tool);
      },
    });

    const distillTool = registered.find((t) => t.name === "handoff_distill");
    assert.ok(distillTool);
    const res = await distillTool.execute({
      sessions: [
        {
          name: "gen3.md",
          content: "Port 127.0.0.1:19840 and src/aurora/checkpoint_writer.py#L88-L109.",
        },
      ],
      maxBytes: 15360,
    });
    assert.equal(res.ok, true);
    assert.equal(res.provider, "dsh");
    assert.match(String(res.handoffMarkdown), /127\.0\.0\.1:19840/);
  });

  it("strips harness noise, enforces UTF-8 byte ceiling cleanly on CJK text, and derives *_stats.json", () => {
    const res = preprocessSessions([
      {
        name: "gen1.md",
        content:
          "<ADDITIONAL_METADATA>ts</ADDITIONAL_METADATA>\n<SYSTEM_MESSAGE>hook</SYSTEM_MESSAGE>\n" +
          "Set AURORA_ENGINE=sqlite_wal on 127.0.0.1:19840 and fix src/aurora/checkpoint_writer.py#L88-L109.",
      },
    ]);
    assert.ok(!res.cleanedSessions[0].content.includes("<ADDITIONAL_METADATA>"));
    assert.ok(res.tailEntities.includes("src/aurora/checkpoint_writer.py#L88-L109"));

    const cjk = "架构演进记录：中文多字节字符测试。".repeat(200);
    const trimmed = enforceUtf8ByteBudget(cjk, 512);
    assert.ok(Buffer.byteLength(trimmed, "utf-8") <= 512);
    assert.match(defaultStatsPath("/tmp/20261222_HANDOFF.md"), /20261222_HANDOFF_stats\.json$/);
  });
});
