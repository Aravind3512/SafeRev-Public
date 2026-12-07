"""Development pipeline contracts; model judgments never grant execution authority."""

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, StrictBool, model_validator

from saferev.claim_contract import (
    Checksum,
    ClaimAssessment,
    ContractModel,
    Identifier,
    ScopedClaim,
    SourceContext,
    SourceDocument,
    Text,
    inspect_assessment,
    reference_matches,
)

Method = Literal["preserve-all", "metadata-only", "direct", "structured", "replace-all-offline"]
MAX_PACKET_BYTES = 200_000
MAX_CATALOG_CLAIMS = 100


def implementation_pin() -> str:
    names = (
        "research_contract.py",
        "research_store.py",
        "research_model.py",
        "research_native.py",
        "research_worker.py",
        "research_admission.py",
        "claim_contract.py",
    )
    return digest(
        {
            name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
            for name in names
        }
    )


def canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def catalog_hash(claims: Sequence[ScopedClaim]) -> str:
    checked = validate_catalog(claims)
    return digest([c.model_dump(mode="json") for c in sorted(checked, key=lambda c: c.claim_id)])


def validate_catalog(claims: Sequence[ScopedClaim]) -> list[ScopedClaim]:
    if len(claims) > MAX_CATALOG_CLAIMS:
        raise ValueError("Research catalog exceeds 100 claims")
    checked = [ScopedClaim.model_validate(c) for c in claims]
    if len({c.claim_id for c in checked}) != len(checked):
        raise ValueError("Duplicate research claim IDs")
    return checked


class DevelopmentProof(ContractModel):
    registry_path: Identifier
    index_path: Identifier
    index_sha256: Checksum
    record_ids: list[Identifier] = Field(min_length=1, max_length=32)


class ResearchPacket(ContractModel):
    version: Literal["research-packet-v1"] = "research-packet-v1"
    material_kind: Literal["AUTHORED_FIXTURE", "REGISTERED_DEVELOPMENT"]
    context: SourceContext
    documents: list[SourceDocument] = Field(min_length=1, max_length=32)
    prior_claims: list[ScopedClaim] = Field(max_length=100)
    prior_inventory_complete: StrictBool
    inventory_reason: Text | None
    # External provenance receipts are required at admission for real material.
    admission_receipt: Checksum | None = None
    development_proof: DevelopmentProof | None = None

    @model_validator(mode="after")
    def bindings(self) -> Self:
        validate_catalog(self.prior_claims)
        if self.prior_inventory_complete != (self.inventory_reason is None):
            raise ValueError("Incomplete prior inventory requires a reason")
        docs = {d.source.model_dump_json(): d for d in self.documents}
        if len(docs) != len(self.documents):
            raise ValueError("Duplicate source document")
        native = {
            (d.source.family, d.source.provider_id, d.source.message_id, d.source.version_id)
            for d in self.documents
        }
        if len(native) != len(docs):
            raise ValueError("Conflicting raw hashes for a native source version")
        required = [
            self.context.current_source,
            *self.context.available_direct_predecessors,
            *(c.source for c in self.prior_claims),
        ]
        if any(s.model_dump_json() not in docs for s in required):
            raise ValueError("Missing current, direct predecessor or prior provenance document")
        missing = [
            *self.context.missing_direct_predecessors,
            *self.context.missing_older_predecessors,
        ]
        if any(reference_matches(r, d.source) for r in missing for d in self.documents):
            raise ValueError("Document contradicts missing predecessor inventory")
        if any(c.source == self.context.current_source for c in self.prior_claims):
            raise ValueError("Current version cannot already supply prior claims")
        for claim in self.prior_claims:
            validate_quotes(claim, self.documents)
        if len(canonical(self.model_dump(mode="json"))) > MAX_PACKET_BYTES:
            raise ValueError("Research packet exceeds 200 KB; no silent truncation")
        return self


class ExtractedCatalog(ContractModel):
    claims: list[ScopedClaim] = Field(max_length=100)
    complete: StrictBool
    reason: Text


class SemanticReview(ContractModel):
    assessment_sha256: Checksum
    verdict: Literal["SUPPORTED", "UNSUPPORTED", "UNCERTAIN"]
    reason: Text
    # This is silver judgment, not a second execution-authorization flag.
    limitations: Text


class ResearchPermit(ContractModel):
    purpose: Literal["LOCAL_RESEARCH"]
    catalog_id: Identifier
    packet_sha256: Checksum
    expected_state_sha256: Checksum
    method: Method
    implementation_sha256: Checksum
    model_config_sha256: Checksum
    allow_apply: StrictBool
    issued_by: Literal["LOCAL_USER_WORKFLOW"] = "LOCAL_USER_WORKFLOW"


def validate_quotes(claim: ScopedClaim, documents: Sequence[SourceDocument]) -> None:
    claim = ScopedClaim.model_validate(claim)
    for quote in claim.citations:
        fields = [
            f
            for d in documents
            if d.source == quote.source
            for f in d.fields
            if (f.field_path, f.field_index) == (quote.field_path, quote.field_index)
        ]
        if len(fields) != 1 or fields[0].text[quote.start : quote.end] != quote.quote:
            raise ValueError("Claim citation is not bound to the supplied source")


def validate_extraction(extracted: ExtractedCatalog, packet: ResearchPacket) -> ExtractedCatalog:
    extracted = ExtractedCatalog.model_validate(extracted)
    validate_catalog(extracted.claims)
    for claim in extracted.claims:
        if claim.source != packet.context.current_source or not claim.active:
            raise ValueError("Extraction requires active claims bound to current source")
        validate_quotes(claim, packet.documents)
    return extracted


def _known_scope(claim: ScopedClaim) -> bool:
    return (
        claim.geography.status == "KNOWN"
        and bool(claim.geography.identifiers)
        and claim.affected_scope.status != "UNKNOWN"
        and all(b.status != "UNKNOWN" for p in claim.validity_periods for b in (p.start, p.end))
    )


def guarded_replay(
    packet: ResearchPacket,
    assessment: ClaimAssessment,
    review: SemanticReview,
    permit: ResearchPermit,
    catalog: Sequence[ScopedClaim],
) -> list[ScopedClaim]:
    """Pure atomic scoped replay; the store commits state/history with a separate CAS."""
    packet = ResearchPacket.model_validate(packet)
    assessment = ClaimAssessment.model_validate(assessment)
    review = SemanticReview.model_validate(review)
    permit = ResearchPermit.model_validate(permit)
    before = validate_catalog(catalog)
    if not permit.allow_apply or permit.method not in {"structured", "direct"}:
        raise ValueError("Permit does not authorize guarded application")
    if permit.packet_sha256 != digest(packet.model_dump(mode="json")):
        raise ValueError("Permit packet mismatch")
    if permit.expected_state_sha256 != catalog_hash(before):
        raise ValueError("Stale expected state")
    if catalog_hash(packet.prior_claims) != catalog_hash(before):
        raise ValueError("Packet prior inventory differs from research catalog")
    if assessment.context != packet.context:
        raise ValueError("Assessment altered supplied source context")
    if review.assessment_sha256 != digest(assessment.model_dump(mode="json")):
        raise ValueError("Review does not bind the exact proposal")
    if review.verdict != "SUPPORTED":
        raise ValueError("Semantic review did not support the proposal")
    if not packet.prior_inventory_complete:
        raise ValueError("Unknown/partial prior inventory cannot authorize execution")
    if packet.context.older_context_status != "COMPLETE":
        raise ValueError("Incomplete ancestry cannot authorize research execution")
    inspection = inspect_assessment(assessment, before, packet.documents)
    if not inspection.structurally_consistent:
        raise ValueError("; ".join(inspection.issues))
    if assessment.decision not in {"APPLY", "PRESERVE"}:
        return before
    scoped = [o.expected_claim for o in assessment.operations if o.expected_claim is not None]
    scoped += [o.proposed_claim for o in assessment.operations if o.proposed_claim is not None]
    scoped += [e.expected_claim for e in assessment.no_change_evidence]
    if any(not _known_scope(c) for c in scoped):
        raise ValueError("Unresolved geography, affected scope or time requires deferral")
    indexed = {c.claim_id: c for c in before}
    for operation in assessment.operations:
        old, new = operation.expected_claim, operation.proposed_claim
        if operation.operation == "ADD":
            assert new is not None
            if new.claim_id in indexed:
                raise ValueError("ADD collides with existing historical ID")
            indexed[new.claim_id] = new
        elif operation.operation == "REPLACE":
            assert old is not None and new is not None
            # A scope expansion/entity change needs a separately inventoried target.
            if (old.entity, old.predicate, old.geography, old.affected_scope) != (
                new.entity,
                new.predicate,
                new.geography,
                new.affected_scope,
            ):
                raise ValueError("Target correspondence/scope change is not established")
            indexed[old.claim_id] = new
        elif operation.operation == "RETRACT":
            assert old is not None
            indexed[old.claim_id] = ScopedClaim.model_validate(
                {**old.model_dump(), "active": False}
            )
        else:
            assert old is not None
            # Retain original source/citations in prior ledger; bind refreshed support here.
            indexed[old.claim_id] = ScopedClaim.model_validate(
                {
                    **old.model_dump(),
                    "source": packet.context.current_source,
                    "citations": operation.support.citations,
                }
            )
    return validate_catalog(list(indexed.values()))
