# `dsh-session-handoff` (`v0.2.2`)

Pure TypeScript **DeepSeek Harness (`dsh`) / Cordis** adapter package for **Session Handoff**.

Lives in the `session-handoff` monorepo under `packages/dsh-session-handoff/` without interfering with the root Antigravity plugin manifest.

---

## Features

- **Cordis Plugin Kernel Native**: Exports standard `name`, `version`, `reusable`, and `apply(ctx, config)` entry points plus a ready-to-use [`cordis.patch.yml`](./cordis.patch.yml) layer and `package.json` `dsh.bundle` metadata.
- **Zero-Dependency Stage-1 Preprocessor (`handoff_preprocess`)**: Deterministically strips `<ADDITIONAL_METADATA>` / `<SYSTEM_MESSAGE>` noise, extracts atomic facts (`file#L`, `host:port`, `ENV=VALUE`), and enforces UTF-8 byte budgets safely across CJK / emoji text.
- **600s CLI Distillation Bridge (`handoff_distill`)**: Invokes the root `session-handoff distill` Route B pipeline with a 600-second timeout and automatically writes companion `*_stats.json` telemetry files.

---

## Installation & Configuration (`dsh`)

### Option A: Cordis Patch Layer (`cordis.patch.yml`)

```yaml
- insert:
    - id: session-handoff
      name: dsh-session-handoff
      disabled: false
      config:
        provider: external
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
| `handoff_status` | Returns active `dsh-session-handoff` version and configuration. |
| `handoff_preprocess` | Runs pure-TS deterministic Stage-1 noise stripping & atomic fact extraction. |
| `handoff_distill` | Bridges to `session-handoff distill` with 600s timeout and `*_stats.json` output. |

---

## Typecheck, Build & Test

```bash
npm --prefix packages/dsh-session-handoff run typecheck
npm --prefix packages/dsh-session-handoff run build
npm --prefix packages/dsh-session-handoff test
```

## License

MIT
