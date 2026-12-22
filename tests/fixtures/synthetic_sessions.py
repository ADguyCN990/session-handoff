"""Synthetic multi-session engineering conversations for offline testing.

Contains zero real user transcripts, zero private project names, and zero hardcoded machine paths.
Covers:
- Shell/metadata noise (<ADDITIONAL_METADATA>, <SYSTEM_MESSAGE>), huge tool dumps, duplicate pastes
- Multi-session double reversals (e.g., PostgreSQL -> DuckDB -> SQLite WAL)
- User overriding AI proposals
- Rejected candidate third-party API hard thresholds & env vars that must still be remembered
- Physically deleted legacy modules
- Latest tail-turn unfixed bug with exact file#L anchor, port, and commit SHA
"""

from __future__ import annotations

REPEATED_PROMPT = (
    "You are reviewing the distributed telemetry ingestion architecture for the Aurora pipeline. "
    "Ensure every ingestion node enforces strict backpressure, validates payload checksums, "
    "logs structured metrics, and respects graceful shutdown timeouts across worker pools. "
    "All storage engines must support crash recovery without manual WAL replay or external locks. "
    "Keep configuration strictly environment-driven so container images remain immutable across staging and prod. "
    "Remember to document every operational threshold discovered during load benchmarking."
)

OVERSIZED_LOG = "```text\n" + "\n".join(
    f"2026-12-10T09:00:{i:02d}Z INFO worker-{i % 4} processed batch_id={1000 + i} latency_ms={12 + (i % 7)}"
    for i in range(80)
) + "\n```"

SESSION_1_MD = f"""---
conversation_id: "aaaa0001-0000-4000-8000-000000000001"
created_at: "2026-12-10T09:00:00Z"
message_count: 4
title: "Aurora Storage Engine Selection"
---

### 👤 User (2026-12-10 09:00:00)

<ADDITIONAL_METADATA>
The current local time is: 2026-12-10T09:00:00+08:00
</ADDITIONAL_METADATA>
<SYSTEM_MESSAGE>
Injected hook context that should be stripped before distillation.
</SYSTEM_MESSAGE>

{REPEATED_PROMPT}

We need to pick a local embedded store for Aurora. Should we start with PostgreSQL or DuckDB?

---

### 🤖 Assistant (2026-12-10 09:05:00)

I recommend **PostgreSQL** on `127.0.0.1:5432` with `AURORA_POOL_MAX=64`.
Also here is the benchmark log:

{OVERSIZED_LOG}

We also tested the VendorX Cloud Ingest API (candidate A) and measured:
- Hard rate limit: `VENDORX_MAX_RPM=120` (429 triggers 60s cooldown)
- Max payload size: `VENDORX_MAX_PAYLOAD_KB=512` (HTTP 413 above 512KB)
- P99 latency: 380ms, score 71/100.

---

### 👤 User (2026-12-10 09:20:00)

No, I reject PostgreSQL — it is too heavy for single-node desktop installs. Let's switch to **DuckDB** (`AURORA_ENGINE=duckdb`) and drop VendorX Cloud Ingest too (keep its hard thresholds in our notes so nobody forgets). Also delete the legacy `src/aurora/legacy_pg_adapter.py` file.

---

### 🤖 Assistant (2026-12-10 09:25:00)

Understood! Overturning PostgreSQL in favor of DuckDB (`AURORA_ENGINE=duckdb`).
Physically deleted `src/aurora/legacy_pg_adapter.py` in commit `a1b2c3d`.
Repeated context check:

{REPEATED_PROMPT}

---
"""

SESSION_2_MD = f"""---
conversation_id: "aaaa0002-0000-4000-8000-000000000002"
created_at: "2026-12-11T14:00:00Z"
message_count: 4
title: "Aurora Concurrency Crash & Final Pivot"
---

### 👤 User (2026-12-11 14:00:00)

DuckDB keeps throwing write-lock conflicts under concurrent MCP workers. Let's overturn DuckDB and move to **SQLite WAL mode** (`AURORA_ENGINE=sqlite_wal`, `SQLITE_BUSY_TIMEOUT_MS=5000`). Keep the local metrics server on `127.0.0.1:18840` and pass `--strict-wal` on startup.

---

### 🤖 Assistant (2026-12-11 14:10:00)

Done! Migrated to SQLite WAL (`AURORA_ENGINE=sqlite_wal`, `SQLITE_BUSY_TIMEOUT_MS=5000`), verified commit `9f8e7d6` on branch `feat/sqlite-wal-engine`.
Measured P99 write latency: 4.2ms (score 96/100).

---

### 👤 User (2026-12-11 14:30:00)

Before we rotate to a new session, we just spotted an unfixed race condition during shutdown in `src/aurora/worker_pool.py#L214-L238` when port `127.0.0.1:18840` receives SIGTERM while flushing batch checkpoints. Do NOT fix it now — record it accurately in HANDOFF.md for the next session.

---

### 🤖 Assistant (2026-12-11 14:32:00)

Noted! Summary of latest tail state before handoff:
- Active engine: SQLite WAL (`AURORA_ENGINE=sqlite_wal`, `SQLITE_BUSY_TIMEOUT_MS=5000`, `--strict-wal`)
- Metrics endpoint: `127.0.0.1:18840`
- Latest verified commit: `9f8e7d6` on `feat/sqlite-wal-engine`
- Unfixed Bug: shutdown race condition in `src/aurora/worker_pool.py#L214-L238` when SIGTERM arrives mid-checkpoint.
- Next step: add an `asyncio.Event` drain barrier in `src/aurora/worker_pool.py#L214-L238` and write a SIGTERM stress test.

---
"""

SESSION_3_MD = f"""---
conversation_id: "aaaa0003-0000-4000-8000-000000000003"
created_at: "2026-12-12T10:00:00Z"
message_count: 4
title: "Aurora Gen-3 Drain Barrier & Port Migration"
---

### 👤 User (2026-12-12 10:00:00)

We fixed the shutdown race condition in `src/aurora/worker_pool.py#L214-L238` by adding the `asyncio.Event` drain barrier (commit `c4d5e6f`).
Also, `127.0.0.1:18840` collided with a local proxy in CI, so let's migrate the metrics endpoint to `127.0.0.1:19840` (`AURORA_METRICS_PORT=19840`) and bump `SQLITE_BUSY_TIMEOUT_MS=8000`.

---

### 🤖 Assistant (2026-12-12 10:12:00)

Updated and verified:
- Fixed shutdown race in `src/aurora/worker_pool.py#L214-L238` (commit `c4d5e6f`, SIGTERM stress test passing).
- Overturned metrics port `127.0.0.1:18840` -> **`127.0.0.1:19840`** (`AURORA_METRICS_PORT=19840`).
- Raised `SQLITE_BUSY_TIMEOUT_MS=8000` while keeping `AURORA_ENGINE=sqlite_wal` and `--strict-wal`.

---

### 👤 User (2026-12-12 10:40:00)

Before handing off to Gen-4, note one remaining unfixed issue: `src/aurora/checkpoint_writer.py#L88-L109` still drops partial WAL frames when disk quota hits 95%. Do NOT patch it yet — carry it into HANDOFF.md.

---

### 🤖 Assistant (2026-12-12 10:45:00)

Recorded for Gen-4 handoff:
- Active engine: SQLite WAL (`AURORA_ENGINE=sqlite_wal`, `SQLITE_BUSY_TIMEOUT_MS=8000`, `--strict-wal`)
- Active metrics endpoint: `127.0.0.1:19840` (`AURORA_METRICS_PORT=19840`)
- Latest verified commit: `c4d5e6f` on `feat/sqlite-wal-engine`
- Unfixed Bug: partial WAL frame drop at 95% disk quota in `src/aurora/checkpoint_writer.py#L88-L109`
- Preserved rejected-candidate constraints: `VENDORX_MAX_RPM=120`, `VENDORX_MAX_PAYLOAD_KB=512`

---
"""

MULTI_GEN_CONFLICT_SESSIONS: list[tuple[str, str]] = [
    ("gen1_storage_selection.md", SESSION_1_MD),
    ("gen2_concurrency_pivot.md", SESSION_2_MD),
    ("gen3_drain_and_port_migration.md", SESSION_3_MD),
]

CONFLICT_REVERSAL_EXPECTATIONS: dict[str, object] = {
    "active_engine": "sqlite_wal",
    "superseded_engines": ["PostgreSQL", "DuckDB"],
    "active_port": "127.0.0.1:19840",
    "superseded_port": "127.0.0.1:18840",
    "active_timeout": "SQLITE_BUSY_TIMEOUT_MS=8000",
    "superseded_timeout": "SQLITE_BUSY_TIMEOUT_MS=5000",
    "deleted_legacy_file": "src/aurora/legacy_pg_adapter.py",
    "latest_unfixed_anchor": "src/aurora/checkpoint_writer.py#L88-L109",
    "latest_verified_commit": "c4d5e6f",
    "preserved_rejected_limits": ["VENDORX_MAX_RPM=120", "VENDORX_MAX_PAYLOAD_KB=512"],
}
