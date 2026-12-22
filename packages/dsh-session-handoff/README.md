# `dsh-session-handoff` (`v0.2.3`)

Pure TypeScript **DeepSeek Harness (`dsh`) / Cordis** adapter package for **Session Handoff**.

Lives in the `session-handoff` monorepo under `packages/dsh-session-handoff/` without interfering with the root Antigravity plugin manifest.

---

## Features (`v0.2.3`)

- **Native Cordis `ctx.llm` Reuse (0 Python / 0 `uv`)**: Declares `inject = ["tools"]` and dynamically resolves optional `llm` via `ctx.get?.("llm") ?? ctx.llm`, consuming DSH 0.3.0+ `ctx.llm.stream({ provider, model, system, messages })` (`text-delta` only, ignoring `reasoning-delta` / `tool-call-delta`, failing loudly on `error` / `aborted`) to run Stage-1 preprocessing, Later-Wins distillation, Stage-4 tail-entity verification, UTF-8 byte-budget clamping, and companion `*_stats.json` persistence (`provider: "dsh"`) natively in TypeScript.
- **4-Mode Auto Routing (`auto | dsh | external | antigravity`)**:
  - `auto` (default): `ctx.llm ("dsh")` -> external API key (`"external"`) -> official `agy` CLI (`"antigravity"`).
  - If no distillation provider is available, returns clear guidance while keeping `handoff_preprocess` fully usable offline.
- **Aligned `dsh.bundle` Manifest**: `package.json` declares `"dsh": { "bundle": { "patch": "./cordis.patch.yml" } }` pointing directly to the Cordis patch overlay.

---

## Installation & Configuration (`dsh`)

### Option A: Cordis Patch Layer (`cordis.patch.yml`)

```yaml
- insert:
    - id: session-handoff
      name: dsh-session-handoff
      disabled: false
      config:
        provider: auto
        maxBytes: 15360
        timeoutSeconds: 600
        autoWriteStats: true
        pythonCommand: uv
        projectRoot: ../..
```

Launch `dsh` with the patch overlay:

```bash
dsh --patch packages/dsh-session-handoff/cordis.patch.yml
```

### Option B: Bundle Registration

```bash
dsh plugin add github:ADguyCN990/session-handoff#packages/dsh-session-handoff
# or locally:
dsh plugin add ./packages/dsh-session-handoff
```

---

## Registered Tools

| Tool | Description |
| :--- | :--- |
| `handoff_status` | Returns active version, `ctx.llm` readiness, external key status, and auto-routed provider. |
| `handoff_preprocess` | Pure-TS deterministic Stage-1 noise stripping & atomic fact extraction (0 LLM / 0 Python). |
| `handoff_distill` | Distills sessions via `dsh` (`ctx.llm` pure TS) or `external` / `antigravity` CLI bridge and writes `*_stats.json`. |

---

## Typecheck, Build & Test

```bash
npm --prefix packages/dsh-session-handoff run typecheck
npm --prefix packages/dsh-session-handoff run build
npm --prefix packages/dsh-session-handoff test
```

## License

MIT
