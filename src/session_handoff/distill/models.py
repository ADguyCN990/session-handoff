"""Pydantic data models for Route B 4-stage distillation pipeline."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class AtomicFactIndex(BaseModel):
    """Deterministically extracted high-risk literal facts in chronological order."""

    file_anchors: list[str] = Field(default_factory=list)
    ports: list[str] = Field(default_factory=list)
    commits: list[str] = Field(default_factory=list)
    env_and_params: list[str] = Field(default_factory=list)
    cli_flags: list[str] = Field(default_factory=list)

    def to_compact_markdown(self, max_per_category: int = 40) -> str:
        lines: list[str] = []
        if self.file_anchors:
            lines.append(f"- **File Anchors**: {', '.join(f'`{x}`' for x in self.file_anchors[:max_per_category])}")
        if self.ports:
            lines.append(f"- **Ports**: {', '.join(f'`{x}`' for x in self.ports[:max_per_category])}")
        if self.commits:
            lines.append(f"- **Commits**: {', '.join(f'`{x}`' for x in self.commits[:max_per_category])}")
        if self.env_and_params:
            lines.append(f"- **Env/Params**: {', '.join(f'`{x}`' for x in self.env_and_params[:max_per_category])}")
        if self.cli_flags:
            lines.append(f"- **CLI Flags**: {', '.join(f'`{x}`' for x in self.cli_flags[:max_per_category])}")
        return "\n".join(lines) if lines else "- (none extracted)"


class HistoryChunk(BaseModel):
    """A chronologically ordered pre-tail slice for Stage 2 concurrent Map."""

    session_index: int
    chunk_index: int
    timeline_label: str
    source_name: str
    text: str


class Stage1Result(BaseModel):
    """Output of Stage 1 deterministic preprocessing."""

    total_input_bytes: int
    cleaned_total_bytes: int
    atomic_facts: AtomicFactIndex
    tail_passthrough_text: str
    tail_entities: AtomicFactIndex
    history_chunks: list[HistoryChunk] = Field(default_factory=list)
    session_count: int = 1


class DecisionRecord(BaseModel):
    """A single architecture or workflow decision captured in a Map chunk."""

    topic: str = Field(description="Short topic name, e.g. 'storage engine' or 'auth flow'")
    decision: str = Field(description="Exact decision made in this chunk")
    supersedes: str = Field(
        default="",
        description="Previous approach overturned by this decision, if any",
    )
    user_override_of_ai: bool = Field(
        default=False,
        description="True if the user explicitly rejected or corrected an AI proposal here",
    )
    status: Literal["active", "superseded", "rejected"] = Field(
        default="active",
        description="Status as of the end of this chunk",
    )


class ChunkFactCard(BaseModel):
    """Structured fact card extracted by Stage 2 concurrent Map (deepseek-chat)."""

    session_index: int
    chunk_index: int
    timeline_label: str
    decisions: list[DecisionRecord] = Field(default_factory=list)
    metrics_and_thresholds: list[str] = Field(
        default_factory=list,
        description="Measured scores, latency/cost numbers, and third-party API hard limits/env vars/pitfalls (keep even if candidate was later rejected)",
    )
    deleted_baggage: list[str] = Field(
        default_factory=list,
        description="Files, modules, or legacy workarounds physically deleted in this chunk",
    )
    open_bugs: list[str] = Field(
        default_factory=list,
        description="Unresolved bugs with exact file paths and line numbers",
    )
    constraints_and_redlines: list[str] = Field(
        default_factory=list,
        description="Hard constraints, ports, directory boundaries, and compliance rules",
    )


class DistillStats(BaseModel):
    """Telemetry emitted to stats.json and MCP/CLI receipts."""

    ok: bool = True
    inputBytes: int
    outputBytes: int
    compressionRatio: float
    elapsedSec: float
    apiCalls: int = 0
    promptTokens: int = 0
    completionTokens: int = 0
    estimatedCostCny: float = 0.0
    provenanceSupplemented: bool = False
    missingTailEntities: list[str] = Field(default_factory=list)
    reduceFallbackUsed: bool = False
    provider: str = "external"
    fallbackReason: str | None = None
