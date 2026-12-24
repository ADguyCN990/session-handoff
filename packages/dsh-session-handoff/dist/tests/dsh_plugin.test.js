import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { describe, it } from "node:test";
import { apply, DEFAULT_CONFIG, defaultStatsPath, enforceUtf8ByteBudget, inject, name, preprocessSessions, resolveEffectiveProvider, version, } from "../src/index.js";
/**
 * Mirrors DSH 0.3.0-rc.2 `assertToolDefinition` runtime guard.
 */
function assertDshToolDefinition(tool) {
    assert.equal(typeof tool.name, "string");
    assert.ok(tool.name.length > 0);
    assert.equal(typeof tool.description, "string");
    assert.ok(tool.parameters && typeof tool.parameters === "object", `${tool.name} missing parameters`);
    assert.ok(tool.output && typeof tool.output === "object", `${tool.name} missing output`);
    assert.ok(tool.output.schema && typeof tool.output.schema === "object", `${tool.name} missing output.schema`);
    assert.equal(typeof tool.output.render, "function", `${tool.name} missing output.render`);
    assert.equal(typeof tool.execute, "function", `${tool.name} missing execute`);
    // Verify render(args, value) renders the 2nd param (value), NOT the 1st param (args)
    const blocks = tool.output.render({ inputOnly: "SHOULD_NOT_APPEAR" }, { ok: true, resultMarker: "RENDERED_VALUE" });
    assert.ok(Array.isArray(blocks) && blocks.length > 0);
    assert.equal(blocks[0].type, "text");
    assert.match(blocks[0].text, /RENDERED_VALUE/);
    assert.ok(!blocks[0].text.includes("SHOULD_NOT_APPEAR"));
}
describe("dsh-session-handoff v0.2.3 Cordis plugin (DSH 0.3.0-rc.2 compliant)", () => {
    it("exports metadata, optional Cordis inject, aligned dsh.bundle, and passes assertToolDefinition", async () => {
        assert.equal(name, "session-handoff");
        assert.equal(version, "0.2.3");
        assert.deepEqual(inject, ["tools"]);
        const pkgPath = path.resolve("package.json");
        const pkg = JSON.parse(fs.readFileSync(pkgPath, "utf-8"));
        assert.equal(pkg.version, "0.2.3");
        assert.equal(pkg.dsh.bundle.patch, "./cordis.patch.yml");
        const registered = [];
        const cfg = apply({
            tools: {
                register(tool) {
                    assertDshToolDefinition(tool);
                    registered.push(tool);
                },
            },
        });
        assert.equal(cfg.provider, "auto");
        assert.deepEqual(registered.map((t) => t.name).sort(), ["handoff_distill", "handoff_preprocess", "handoff_status"]);
    });
    it("routes auto provider in exact priority: ctx.llm (dsh) -> external key -> agy CLI -> none", () => {
        const fakeLlm = {
            async *stream() {
                yield { type: "text-delta", text: "ok" };
            },
        };
        assert.equal(resolveEffectiveProvider("auto", { llm: fakeLlm }, DEFAULT_CONFIG, {
            env: { DEEPSEEK_API_KEY: "sk-test" },
            agyPath: "/usr/bin/agy",
        }).provider, "dsh");
        assert.equal(resolveEffectiveProvider("auto", {}, DEFAULT_CONFIG, {
            env: { DEEPSEEK_API_KEY: "sk-test" },
            agyPath: "/usr/bin/agy",
        }).provider, "external");
        assert.equal(resolveEffectiveProvider("auto", {}, DEFAULT_CONFIG, {
            env: {},
            agyPath: "/usr/bin/agy",
        }).provider, "antigravity");
        assert.equal(resolveEffectiveProvider("auto", {}, DEFAULT_CONFIG, {
            env: {},
            agyPath: null,
        }).provider, "none");
    });
    it("distills natively via DSH 0.3.0 ctx.llm.stream({ provider, model, messages }) and writes *_stats.json", async () => {
        const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "dsh-handoff-stream-"));
        try {
            const outPath = path.join(tmpDir, "20261222_HANDOFF.md");
            const registered = [];
            let capturedReq;
            apply({
                llm: {
                    async listModels() {
                        return [{ id: "deepseek-v4-flash", provider: "deepseek-official" }];
                    },
                    async *stream(req) {
                        capturedReq = req;
                        yield { type: "block-start" };
                        yield { type: "text-delta", text: "# Session Handoff\n\n" };
                        yield { type: "text-delta", text: "- Active engine: `AURORA_ENGINE=sqlite_wal`\n" };
                        yield { type: "text-delta", text: "- Endpoint: `127.0.0.1:19840`\n" };
                        yield { type: "text-delta", text: "- Anchor: `src/aurora/checkpoint_writer.py#L88-L109`\n" };
                        yield { type: "usage", usage: { inputTokens: 320, outputTokens: 95 } };
                        yield { type: "finish", reason: "stop" };
                    },
                },
                tools: {
                    register(tool) {
                        assertDshToolDefinition(tool);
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
                        content: "<ADDITIONAL_METADATA>ts</ADDITIONAL_METADATA>\n" +
                            "Active: AURORA_ENGINE=sqlite_wal on 127.0.0.1:19840. Fix src/aurora/checkpoint_writer.py#L88-L109.",
                    },
                ],
                outputPath: outPath,
                maxBytes: 15360,
            });
            assert.ok(capturedReq);
            assert.equal(capturedReq.provider, "deepseek-official");
            assert.equal(capturedReq.model, "deepseek-v4-flash");
            assert.ok(Array.isArray(capturedReq.messages));
            assert.equal(capturedReq.messages[0].role, "user");
            assert.equal(capturedReq.messages[0].content[0].type, "text");
            assert.equal(res.ok, true);
            assert.equal(res.provider, "dsh");
            assert.ok(fs.existsSync(outPath));
            const expectedStats = defaultStatsPath(outPath);
            assert.ok(fs.existsSync(expectedStats));
            const stats = JSON.parse(fs.readFileSync(expectedStats, "utf-8"));
            assert.equal(stats.provider, "dsh");
            assert.equal(stats.apiCalls, 1);
            assert.equal(stats.promptTokens, 320);
            assert.equal(stats.completionTokens, 95);
            assert.ok(stats.outputBytes <= 15360);
        }
        finally {
            fs.rmSync(tmpDir, { recursive: true, force: true });
        }
    });
    it("still supports fallback ctx.llm.complete() adapter when stream() is absent", async () => {
        const registered = [];
        apply({
            llm: {
                async complete() {
                    return {
                        content: "# Session Handoff\n- Port `127.0.0.1:19840`\n- Fix `src/aurora/checkpoint_writer.py#L88-L109`",
                        usage: { prompt_tokens: 150, completion_tokens: 40 },
                    };
                },
            },
            tools: {
                register(tool) {
                    assertDshToolDefinition(tool);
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
                content: "<ADDITIONAL_METADATA>ts</ADDITIONAL_METADATA>\n<SYSTEM_MESSAGE>hook</SYSTEM_MESSAGE>\n" +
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
    it("resolves optional llm via ctx.get('llm') dynamically", async () => {
        const registered = [];
        const dynamicLlm = {
            async *stream() {
                yield { type: "text-delta", text: "# Dynamic LLM OK" };
            },
        };
        apply({
            get(serviceName) {
                return serviceName === "llm" ? dynamicLlm : undefined;
            },
            tools: {
                register(tool) {
                    assertDshToolDefinition(tool);
                    registered.push(tool);
                },
            },
        });
        const statusTool = registered.find((t) => t.name === "handoff_status");
        assert.ok(statusTool);
        const status = await statusTool.execute({});
        assert.equal(status.ok, true);
        assert.equal(status.ctxLlmReady, true);
        assert.equal(status.effectiveProvider, "dsh");
    });
    it("ignores reasoning-delta and tool-call-delta chunks, keeping ONLY final text-delta", async () => {
        const registered = [];
        apply({
            llm: {
                async *stream() {
                    yield { type: "reasoning-delta", text: "INTERNAL CHAIN OF THOUGHT MUST BE IGNORED" };
                    yield { type: "tool-call-delta", delta: '{"tool":"ignored"}' };
                    yield { type: "text-delta", text: "# Session Handoff\n- Final Answer `127.0.0.1:19840`" };
                    yield { type: "usage", usage: { inputTokens: 100, outputTokens: 20 } };
                    yield { type: "finish", reason: "stop" };
                },
            },
            tools: {
                register(tool) {
                    assertDshToolDefinition(tool);
                    registered.push(tool);
                },
            },
        });
        const distillTool = registered.find((t) => t.name === "handoff_distill");
        assert.ok(distillTool);
        const res = await distillTool.execute({
            sessions: [{ name: "s1.md", content: "Endpoint 127.0.0.1:19840." }],
            maxBytes: 15360,
        });
        assert.equal(res.ok, true);
        const md = String(res.handoffMarkdown);
        assert.ok(md.includes("Final Answer"));
        assert.ok(!md.includes("INTERNAL CHAIN OF THOUGHT"));
        assert.ok(!md.includes("ignored"));
    });
    it("throws explicit error when ctx.llm.stream terminates with error or aborted", async () => {
        const registered = [];
        apply({
            llm: {
                async *stream() {
                    yield { type: "error", message: "upstream rate limit exceeded" };
                },
            },
            tools: {
                register(tool) {
                    assertDshToolDefinition(tool);
                    registered.push(tool);
                },
            },
        });
        const distillTool = registered.find((t) => t.name === "handoff_distill");
        assert.ok(distillTool);
        let caught = null;
        try {
            await distillTool.execute({
                sessions: [{ name: "s1.md", content: "Endpoint 127.0.0.1:19840." }],
            });
        }
        catch (err) {
            caught = err;
        }
        assert.ok(caught instanceof Error);
        assert.match(caught.message, /error|rate limit/i);
        // Also test finish with reason="aborted"
        const registeredAborted = [];
        apply({
            llm: {
                async *stream() {
                    yield { type: "finish", reason: "aborted" };
                },
            },
            tools: {
                register(tool) {
                    registeredAborted.push(tool);
                },
            },
        });
        const abortTool = registeredAborted.find((t) => t.name === "handoff_distill");
        assert.ok(abortTool);
        let caughtAbort = null;
        try {
            await abortTool.execute({
                sessions: [{ name: "s1.md", content: "Endpoint 127.0.0.1:19840." }],
            });
        }
        catch (err) {
            caughtAbort = err;
        }
        assert.ok(caughtAbort instanceof Error);
        assert.match(caughtAbort.message, /aborted/i);
    });
});
