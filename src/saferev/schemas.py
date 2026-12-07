"""Typed boundary models for SafeRev Demo-1."""

from enum import StrEnum
from pathlib import Path
from typing import Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    """Base model that rejects undeclared fields."""

    model_config = ConfigDict(extra="forbid")


class Decision(StrEnum):
    """A model recommendation for handling an update."""

    APPLY = "APPLY"
    NOOP = "NOOP"
    DEFER = "DEFER"


class Operation(StrEnum):
    """Supported deterministic state operations."""

    ADD = "ADD"
    REPLACE = "REPLACE"
    RETRACT = "RETRACT"
    CONFIRM = "CONFIRM"


class RawMessage(StrictModel):
    """Metadata for an immutable raw source message."""

    source: str = Field(min_length=1, max_length=100)
    source_message_id: str = Field(min_length=1, max_length=500)
    fetched_at: AwareDatetime
    content_type: str = Field(min_length=1, max_length=200)
    raw_path: Path
    checksum_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class NormalizedMessage(StrictModel):
    """Normalized subset of a CAP message."""

    message_id: str = Field(min_length=1, max_length=500)
    source: str = Field(min_length=1, max_length=100)
    message_type: str = Field(min_length=1, max_length=100)
    sent_at: AwareDatetime
    effective_at: AwareDatetime | None = None
    expires_at: AwareDatetime | None = None
    references: list[str] = Field(default_factory=list, max_length=100)
    headline: str | None = Field(default=None, max_length=1_000)
    description: str | None = Field(default=None, max_length=100_000)
    instruction: str | None = Field(default=None, max_length=100_000)
    area_description: str | None = Field(default=None, max_length=10_000)
    severity: str | None = Field(default=None, max_length=100)
    urgency: str | None = Field(default=None, max_length=100)
    certainty: str | None = Field(default=None, max_length=100)
    raw_path: Path
    event_type: str = Field(default="Unknown", max_length=200)
    source_url: str | None = Field(default=None, max_length=2000)
    structured_fields: dict[str, object] = Field(default_factory=dict)
    archived: bool = False


class EvidenceFinding(StrictModel):
    """A model interpretation tied to an exact source excerpt."""

    issue: str = Field(min_length=1, max_length=200)
    explanation: str = Field(min_length=1, max_length=800)
    evidence_span: str = Field(min_length=1, max_length=2000)


class AlertAnalysis(StrictModel):
    """Read-only LLM output; never an instruction to mutate source records."""

    summary: str = Field(min_length=1, max_length=800)
    findings: list[EvidenceFinding] = Field(min_length=1, max_length=6)
    uncertainty: str = Field(max_length=800)


class AnalysisRecord(StrictModel):
    analysis_id: str
    created_at: AwareDatetime
    model: str
    source: str
    message_id: str
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_json: str
    analysis: AlertAnalysis


class Claim(StrictModel):
    """An atomic public-safety claim."""

    claim_id: str = Field(min_length=1, max_length=200)
    entity: str = Field(min_length=1, max_length=500)
    predicate: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=2_000)
    active: bool
    source_message_id: str = Field(min_length=1, max_length=500)
    evidence_span: str = Field(min_length=1, max_length=10_000)


class RevisionOperation(StrictModel):
    """One proposed atomic change with operation-specific shape validation."""

    operation: Operation
    target_claim_id: str | None = Field(default=None, min_length=1, max_length=200)
    new_claim_id: str | None = Field(default=None, min_length=1, max_length=200)
    entity: str | None = Field(default=None, min_length=1, max_length=500)
    predicate: str | None = Field(default=None, min_length=1, max_length=200)
    new_value: str | None = Field(default=None, min_length=1, max_length=2_000)
    evidence_span: str = Field(min_length=1, max_length=10_000)

    @model_validator(mode="after")
    def validate_shape(self) -> Self:
        """Reject fields that do not belong to the selected operation."""
        present = {
            "target": self.target_claim_id is not None,
            "new_id": self.new_claim_id is not None,
            "entity": self.entity is not None,
            "predicate": self.predicate is not None,
            "value": self.new_value is not None,
        }
        required: dict[Operation, set[str]] = {
            Operation.ADD: {"new_id", "entity", "predicate", "value"},
            Operation.REPLACE: {"target", "value"},
            Operation.RETRACT: {"target"},
            Operation.CONFIRM: {"target"},
        }
        if {name for name, exists in present.items() if exists} != required[self.operation]:
            raise ValueError(f"invalid field shape for {self.operation.value}")
        return self


class RevisionProposal(StrictModel):
    """Schema-constrained model output awaiting deterministic validation."""

    decision: Decision
    operations: list[RevisionOperation] = Field(default_factory=list, max_length=20)
    confidence: float = Field(ge=0.0, le=1.0)
    summary: str = Field(max_length=300)

    @model_validator(mode="after")
    def validate_decision(self) -> Self:
        """Ensure mutation decisions and operation counts agree."""
        if self.decision is Decision.APPLY and not self.operations:
            raise ValueError("APPLY requires at least one operation")
        if self.decision is not Decision.APPLY and self.operations:
            raise ValueError("NOOP and DEFER must not include operations")
        return self
