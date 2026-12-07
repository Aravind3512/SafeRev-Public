"""Additive scoped-claim v1 contracts and read-only structural diagnostics.

Nothing here extracts real claims, proves entailment, merges state, or authorizes
execution. The legacy schemas and executor remain separate and unchanged.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    field_validator,
    model_validator,
)

from saferev.schemas import Claim

Text = Annotated[
    str, StringConstraints(strict=True, min_length=1, max_length=10_000, pattern=r"\S")
]
Identifier = Annotated[
    str, StringConstraints(strict=True, min_length=1, max_length=500, pattern=r"\S")
]
Checksum = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
Family = Literal["NWS", "IPAWS", "GTFS_RT", "WZDX"]


class ContractModel(BaseModel):
    """Reject extras and revalidate model instances, including unchecked copies."""

    model_config = ConfigDict(extra="forbid", revalidate_instances="always")

    @field_validator(
        "execution_authorized",
        "lossless_projection",
        "executable_conversion",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def reject_coerced_false(cls, value: object) -> object:
        if value is not False:
            raise ValueError("read-only flag must be literal boolean false")
        return value


class SourceIdentity(ContractModel):
    family: Family
    provider_id: Identifier
    message_id: Identifier
    version_id: Identifier
    raw_sha256: Checksum


class SourceReference(ContractModel):
    """Declared key for unavailable records; never fabricate version/raw bindings."""

    family: Family
    provider_id: Identifier
    message_id: Identifier
    version_id: Identifier | None
    raw_sha256: Checksum | None
    identity_reason: Text | None

    @model_validator(mode="after")
    def validate_reference(self) -> Self:
        if self.version_id is None or self.raw_sha256 is None:
            if self.identity_reason is None:
                raise ValueError("unavailable reference version/checksum requires explicit reason")
        elif self.identity_reason is not None:
            raise ValueError("fully bound reference cannot carry an unknown identity reason")
        return self


def reference_matches(reference: SourceReference, source: SourceIdentity) -> bool:
    """Compare declared known keys only, without authenticating source links."""
    reference = SourceReference.model_validate(reference.model_dump())
    source = SourceIdentity.model_validate(source.model_dump())
    return (
        reference.family == source.family
        and reference.provider_id == source.provider_id
        and reference.message_id == source.message_id
        and (reference.version_id is None or reference.version_id == source.version_id)
        and (reference.raw_sha256 is None or reference.raw_sha256 == source.raw_sha256)
    )


class ScopeIdentifier(ContractModel):
    namespace: Identifier
    identifier: Identifier
    kind: Literal[
        "geography", "road", "lane", "direction", "route", "trip", "stop", "vehicle", "other"
    ]


class Geography(ContractModel):
    status: Literal["KNOWN", "UNKNOWN"]
    identifiers: list[ScopeIdentifier] = Field(max_length=100)
    description: Text | None
    reason: Text | None

    @model_validator(mode="after")
    def validate_scope(self) -> Self:
        if self.status == "KNOWN":
            if (not self.identifiers and self.description is None) or self.reason is not None:
                raise ValueError("known geography requires identifiers/description and no reason")
            if any(item.kind != "geography" for item in self.identifiers):
                raise ValueError("geography identifiers must have geography kind")
        elif self.identifiers or self.description is not None or self.reason is None:
            raise ValueError("unknown geography requires reason and no guessed geography")
        if len({item.model_dump_json() for item in self.identifiers}) != len(self.identifiers):
            raise ValueError("duplicate geography identifier")
        return self


class AffectedScope(ContractModel):
    status: Literal["KNOWN", "UNKNOWN", "NOT_APPLICABLE"]
    identifiers: list[ScopeIdentifier] = Field(max_length=100)
    reason: Text | None

    @model_validator(mode="after")
    def validate_scope(self) -> Self:
        if self.status == "KNOWN":
            if not self.identifiers or self.reason is not None:
                raise ValueError("known affected scope requires identifiers and no reason")
            if any(item.kind == "geography" for item in self.identifiers):
                raise ValueError("affected scope must use sub-entity identifiers")
        elif self.identifiers or self.reason is None:
            raise ValueError(
                "unknown/not-applicable affected scope requires reason, no identifiers"
            )
        if len({item.model_dump_json() for item in self.identifiers}) != len(self.identifiers):
            raise ValueError("duplicate affected identifier")
        return self


class TimeBound(ContractModel):
    status: Literal["KNOWN", "UNKNOWN", "UNBOUNDED"]
    instant: AwareDatetime | None
    reason: Text | None

    @field_validator("instant", mode="before")
    @classmethod
    def reject_numeric_time(cls, value: object) -> object:
        if value is not None and not isinstance(value, (str, datetime)):
            raise ValueError(
                "time instant must be an aware ISO string or datetime, not numeric epoch"
            )
        if isinstance(value, str):
            # Do not let AwareDatetime coerce numeric strings into Unix timestamps.
            try:
                datetime.fromisoformat(value)
            except ValueError as error:
                raise ValueError("time instant must be an ISO datetime string") from error
        return value

    @model_validator(mode="after")
    def validate_bound(self) -> Self:
        if self.status == "KNOWN":
            if self.instant is None or self.reason is not None:
                raise ValueError("known time bound requires an aware instant and no reason")
        elif self.instant is not None or self.reason is None:
            raise ValueError("unknown/unbounded time bound requires reason and no instant")
        return self


class ValidityPeriod(ContractModel):
    """Separate periods; unknown bounds are not assumed to extend forever."""

    start: TimeBound
    end: TimeBound

    @model_validator(mode="after")
    def validate_order(self) -> Self:
        if (
            self.start.instant is not None
            and self.end.instant is not None
            and self.start.instant >= self.end.instant
        ):
            raise ValueError("validity start must precede end")
        return self


class FieldQuotation(ContractModel):
    """A half-open character range within one indexed normalized source field."""

    source: SourceIdentity
    field_path: Identifier
    field_index: StrictInt = Field(ge=0)
    start: StrictInt = Field(ge=0)
    end: StrictInt = Field(gt=0)
    quote: Text

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        if self.end - self.start != len(self.quote):
            raise ValueError("quotation range must equal quote length")
        return self


class ScopedClaim(ContractModel):
    contract_version: Literal["scoped-claim-v1"]
    claim_id: Identifier
    entity: Identifier
    predicate: Identifier
    value: Text
    active: StrictBool
    geography: Geography
    affected_scope: AffectedScope
    validity_periods: list[ValidityPeriod] = Field(min_length=1, max_length=100)
    source: SourceIdentity
    citations: list[FieldQuotation] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_provenance(self) -> Self:
        if any(citation.source != self.source for citation in self.citations):
            raise ValueError("claim citations must bind to the claim source identity/checksum")
        return self


class SourceContext(ContractModel):
    relation: Literal["NEW_ALERT", "UPDATE", "CANCEL", "OTHER"]
    current_source: SourceIdentity
    header_only: StrictBool
    declared_predecessors: list[SourceReference] = Field(max_length=100)
    available_direct_predecessors: list[SourceIdentity] = Field(max_length=100)
    missing_direct_predecessors: list[SourceReference] = Field(max_length=100)
    missing_older_predecessors: list[SourceReference] = Field(max_length=100)
    older_context_status: Literal["COMPLETE", "GAPS", "UNKNOWN"]
    context_reason: Text | None

    @model_validator(mode="after")
    def validate_context(self) -> Self:
        lists: list[Sequence[SourceIdentity | SourceReference]] = [
            self.declared_predecessors,
            self.available_direct_predecessors,
            self.missing_direct_predecessors,
            self.missing_older_predecessors,
        ]
        keys = [{item.model_dump_json() for item in items} for items in lists]
        if any(len(key) != len(items) for key, items in zip(keys, lists, strict=True)):
            raise ValueError("duplicate context identity")
        for references in (self.declared_predecessors, self.missing_older_predecessors):
            for position, left in enumerate(references):
                for right in references[position + 1 :]:
                    same_key = (
                        left.family == right.family
                        and left.provider_id == right.provider_id
                        and left.message_id == right.message_id
                    )
                    overlapping_version = (
                        left.version_id is None
                        or right.version_id is None
                        or left.version_id == right.version_id
                    )
                    if same_key and overlapping_version:
                        raise ValueError("duplicate/overlapping declared predecessor identity")
        matches = [
            [
                position
                for position, reference in enumerate(self.declared_predecessors)
                if reference_matches(reference, source)
            ]
            for source in self.available_direct_predecessors
        ]
        if any(len(match) != 1 for match in matches):
            raise ValueError("available predecessor must match exactly one declared reference")
        matched_positions = [match[0] for match in matches]
        if len(set(matched_positions)) != len(matched_positions):
            raise ValueError("declared reference ambiguously matches multiple available records")
        available_keys = {
            self.declared_predecessors[position].model_dump_json() for position in matched_positions
        }
        if available_keys & keys[2] or available_keys | keys[2] != keys[0]:
            raise ValueError(
                "available/missing direct identities must partition declared references"
            )
        if (
            any(
                reference_matches(reference, self.current_source)
                for reference in self.declared_predecessors + self.missing_older_predecessors
            )
            or self.current_source in self.available_direct_predecessors
        ):
            raise ValueError("context cannot reference current source as a predecessor")
        if self.relation == "NEW_ALERT" and any(lists):
            raise ValueError("new alert cannot invent a predecessor")
        if self.header_only and self.relation != "CANCEL":
            raise ValueError("header-only contract is restricted to cancellation")
        if self.older_context_status == "COMPLETE":
            if self.missing_older_predecessors or self.context_reason is not None:
                raise ValueError("complete older context cannot contain gaps/reason")
        elif self.context_reason is None:
            raise ValueError("gaps/unknown context must retain a reason")
        if self.older_context_status == "GAPS" and not self.missing_older_predecessors:
            raise ValueError("older GAPS status requires missing predecessor identities")
        return self


class Support(ContractModel):
    """Authored support assertion; its presence is not semantic proof."""

    statement: Text
    citations: list[FieldQuotation] = Field(min_length=1, max_length=100)
    semantic_status: Literal["NOT_EVALUATED", "REVIEWER_ASSERTED"]


class ClaimOperation(ContractModel):
    operation: Literal["ADD", "REPLACE", "RETRACT", "CONFIRM"]
    expected_claim: ScopedClaim | None
    proposed_claim: ScopedClaim | None
    support: Support

    @model_validator(mode="after")
    def validate_operation(self) -> Self:
        expected, proposed = self.expected_claim, self.proposed_claim
        if self.operation == "ADD":
            if expected is not None or proposed is None or not proposed.active:
                raise ValueError(
                    "ADD requires active proposed claim and no invented expected claim"
                )
        else:
            if expected is None or not expected.active:
                raise ValueError("targeted operation requires an active full expected snapshot")
            if self.operation == "REPLACE":
                if (
                    proposed is None
                    or not proposed.active
                    or proposed.claim_id != expected.claim_id
                ):
                    raise ValueError("REPLACE requires active proposed claim with same claim ID")
                if claim_content(proposed) == claim_content(expected):
                    raise ValueError(
                        "REPLACE requires changed content; use CONFIRM for new support"
                    )
            elif proposed is not None:
                raise ValueError("RETRACT/CONFIRM carry expected snapshot and support only")
        return self


class NoChangeEvidence(ContractModel):
    expected_claim: ScopedClaim
    support: Support


class LifecycleAssessment(ContractModel):
    action: Literal["NONE", "SUPERSEDE_REFERENCED_ALERT", "CANCEL_REFERENCED_ALERT"]
    referenced_sources: list[SourceReference] = Field(max_length=100)
    reason: Text


class ClaimAssessment(ContractModel):
    contract_version: Literal["claim-assessment-v1"]
    decision: Literal["APPLY", "PRESERVE", "DEFER", "NOT_ASSESSED"]
    context: SourceContext
    lifecycle: LifecycleAssessment
    operations: list[ClaimOperation] = Field(max_length=100)
    no_change_evidence: list[NoChangeEvidence] = Field(max_length=100)
    reason: Text
    execution_authorized: Literal[False]

    @field_validator("execution_authorized", mode="before")
    @classmethod
    def reject_coerced_authorization(cls, value: object) -> object:
        if value is not False:
            raise ValueError("execution_authorized must be literal boolean false")
        return value

    @model_validator(mode="after")
    def validate_assessment(self) -> Self:
        if (self.decision == "APPLY") != bool(self.operations):
            raise ValueError("only APPLY requires operations")
        if (self.decision == "PRESERVE") != bool(self.no_change_evidence):
            raise ValueError("only PRESERVE requires supported named no-change evidence")
        if self.context.missing_direct_predecessors and self.decision in {"APPLY", "PRESERVE"}:
            raise ValueError("missing direct context requires DEFER/NOT_ASSESSED")
        if self.context.header_only and self.decision not in {"DEFER", "NOT_ASSESSED"}:
            raise ValueError("header-only Cancel permits lifecycle-only DEFER/NOT_ASSESSED")
        if self.context.relation == "NEW_ALERT" and any(
            item.operation != "ADD" for item in self.operations
        ):
            raise ValueError("new alert cannot target an invented predecessor snapshot")
        snapshots = [
            item.expected_claim for item in self.operations if item.expected_claim is not None
        ]
        snapshots += [item.expected_claim for item in self.no_change_evidence]
        if any(
            snapshot.source not in self.context.available_direct_predecessors
            for snapshot in snapshots
        ):
            raise ValueError("expected snapshot provenance must match available direct context")
        current = self.context.current_source
        supports = [item.support for item in self.operations] + [
            item.support for item in self.no_change_evidence
        ]
        if any(citation.source != current for item in supports for citation in item.citations):
            raise ValueError("assessment support must bind to current source")
        if any(
            item.proposed_claim is not None and item.proposed_claim.source != current
            for item in self.operations
        ):
            raise ValueError("proposed claim must bind to current source")
        target_ids = [
            item.expected_claim.claim_id
            for item in self.operations
            if item.expected_claim is not None
        ]
        target_ids += [item.expected_claim.claim_id for item in self.no_change_evidence]
        if len(set(target_ids)) != len(target_ids):
            raise ValueError("an expected claim may be assessed only once")
        add_ids = [
            item.proposed_claim.claim_id
            for item in self.operations
            if item.operation == "ADD" and item.proposed_claim is not None
        ]
        if len(set(add_ids)) != len(add_ids) or set(add_ids) & set(target_ids):
            raise ValueError("duplicate/intersecting ADD and target claim IDs")
        life = self.lifecycle
        if life.action == "NONE":
            if life.referenced_sources:
                raise ValueError("NONE lifecycle action cannot carry references")
        else:
            expected_relation = "CANCEL" if life.action == "CANCEL_REFERENCED_ALERT" else "UPDATE"
            if self.context.relation != expected_relation or not life.referenced_sources:
                raise ValueError("lifecycle action requires matching relation and references")
            if any(
                item not in self.context.declared_predecessors for item in life.referenced_sources
            ):
                raise ValueError("lifecycle reference must be declared by current source")
            if len({item.model_dump_json() for item in life.referenced_sources}) != len(
                life.referenced_sources
            ):
                raise ValueError("duplicate lifecycle reference")
        return self


def claim_content(claim: ScopedClaim) -> dict[str, object]:
    """Canonical structural content; excludes ID/provenance, not semantic normalization."""
    checked = ScopedClaim.model_validate(claim.model_dump())
    return checked.model_dump(mode="json", exclude={"claim_id", "source", "citations"})


class CatalogDiagnostic(ContractModel):
    candidate_id: Identifier
    existing_id: Identifier | None
    kind: Literal[
        "NEW_CANDIDATE",
        "EXACT_DUPLICATE",
        "ID_CONFLICT",
        "DUPLICATE_CANDIDATE",
        "OVERLAPPING_VALUE_CONFLICT",
        "SEMANTIC_DUPLICATE_AMBIGUITY",
    ]
    disposition: Literal[
        "STRUCTURAL_CANDIDATE_ONLY", "ALREADY_PRESENT", "REVIEW_REQUIRED", "DEFER_REQUIRED"
    ]
    reason: Text
    execution_authorized: Literal[False] = False


def _scope_relation(first: ScopedClaim, second: ScopedClaim) -> Literal["SAME", "UNKNOWN"]:
    if first.geography.status == "UNKNOWN" or second.geography.status == "UNKNOWN":
        return "UNKNOWN"
    if first.affected_scope.status == "UNKNOWN" or second.affected_scope.status == "UNKNOWN":
        return "UNKNOWN"
    if first.geography == second.geography and first.affected_scope == second.affected_scope:
        return "SAME"
    # Different labels/identifiers might overlap or alias: source policy is deferred to 1.6.
    return "UNKNOWN"


def _period_relation(
    first: ScopedClaim, second: ScopedClaim
) -> Literal["OVERLAP", "DISJOINT", "UNKNOWN"]:
    unknown = False
    for left in first.validity_periods:
        for right in second.validity_periods:
            if any(
                bound.status == "UNKNOWN"
                for bound in (left.start, left.end, right.start, right.end)
            ):
                unknown = True
                continue
            if (
                left.end.instant is not None
                and right.start.instant is not None
                and left.end.instant <= right.start.instant
            ):
                continue
            if (
                right.end.instant is not None
                and left.start.instant is not None
                and right.end.instant <= left.start.instant
            ):
                continue
            return "OVERLAP"
    return "UNKNOWN" if unknown else "DISJOINT"


def _checked_catalog(catalog: Sequence[ScopedClaim]) -> list[ScopedClaim]:
    if len(catalog) > 1000:
        raise ValueError("catalog exceeds 1000 claims")
    checked = [ScopedClaim.model_validate(item.model_dump()) for item in catalog]
    if len({item.claim_id for item in checked}) != len(checked):
        raise ValueError("catalog contains duplicate claim IDs")
    return checked


def inspect_candidate(
    candidate: ScopedClaim, catalog: Sequence[ScopedClaim]
) -> list[CatalogDiagnostic]:
    """Conservative structural comparison only; preserve all inputs, never merge."""
    candidate = ScopedClaim.model_validate(candidate.model_dump())
    checked = _checked_catalog(catalog)
    diagnostics: list[CatalogDiagnostic] = []
    for existing in checked:
        kind: Literal[
            "EXACT_DUPLICATE",
            "ID_CONFLICT",
            "DUPLICATE_CANDIDATE",
            "OVERLAPPING_VALUE_CONFLICT",
            "SEMANTIC_DUPLICATE_AMBIGUITY",
        ]
        disposition: Literal["ALREADY_PRESENT", "REVIEW_REQUIRED", "DEFER_REQUIRED"]
        if candidate == existing:
            kind, disposition = "EXACT_DUPLICATE", "ALREADY_PRESENT"
            reason = "Identical validated record is present; no new claim or merge."
        elif candidate.claim_id == existing.claim_id:
            kind, disposition = "ID_CONFLICT", "DEFER_REQUIRED"
            reason = "Claim ID is occupied by a different snapshot; use explicit targeted review."
        elif candidate.entity == existing.entity and candidate.predicate == existing.predicate:
            if claim_content(candidate) == claim_content(existing):
                kind, disposition = "DUPLICATE_CANDIDATE", "REVIEW_REQUIRED"
                reason = (
                    "Same structural content has different ID/provenance; identity is unresolved."
                )
            elif (
                _scope_relation(candidate, existing) == "SAME"
                and _period_relation(candidate, existing) == "OVERLAP"
                and candidate.active
                and existing.active
                and candidate.value != existing.value
            ):
                kind, disposition = "OVERLAPPING_VALUE_CONFLICT", "DEFER_REQUIRED"
                reason = (
                    "Active values differ within identical scope and known overlapping periods."
                )
            else:
                kind, disposition = "SEMANTIC_DUPLICATE_AMBIGUITY", "REVIEW_REQUIRED"
                reason = (
                    "Scope/time/value relationship is not resolved by structural comparison; "
                    "unknown scope is not global and unknown time is not all-time."
                )
        else:
            continue
        diagnostics.append(
            CatalogDiagnostic(
                candidate_id=candidate.claim_id,
                existing_id=existing.claim_id,
                kind=kind,
                disposition=disposition,
                reason=reason,
            )
        )
    if not diagnostics and (
        candidate.geography.status == "UNKNOWN"
        or candidate.affected_scope.status == "UNKNOWN"
        or any(
            bound.status == "UNKNOWN"
            for period in candidate.validity_periods
            for bound in (period.start, period.end)
        )
    ):
        diagnostics.append(
            CatalogDiagnostic(
                candidate_id=candidate.claim_id,
                existing_id=None,
                kind="SEMANTIC_DUPLICATE_AMBIGUITY",
                disposition="REVIEW_REQUIRED",
                reason="Unknown scope/time requires explicit review, even with an empty catalog.",
            )
        )
    if not diagnostics:
        diagnostics.append(
            CatalogDiagnostic(
                candidate_id=candidate.claim_id,
                existing_id=None,
                kind="NEW_CANDIDATE",
                disposition="STRUCTURAL_CANDIDATE_ONLY",
                reason="No structural match; semantic aliases/duplicates remain unassessed.",
            )
        )
    return diagnostics


class SourceField(ContractModel):
    field_path: Identifier
    field_index: StrictInt = Field(ge=0)
    text: Annotated[str, StringConstraints(strict=True, max_length=100_000)]


class SourceDocument(ContractModel):
    source: SourceIdentity
    fields: list[SourceField] = Field(max_length=1000)

    @model_validator(mode="after")
    def validate_fields(self) -> Self:
        keys = {(item.field_path, item.field_index) for item in self.fields}
        if len(keys) != len(self.fields):
            raise ValueError("duplicate indexed source field")
        return self


class AssessmentInspection(ContractModel):
    contract_version: Literal["assessment-inspection-v1"] = "assessment-inspection-v1"
    structurally_consistent: StrictBool
    issues: list[Text]
    catalog_diagnostics: list[CatalogDiagnostic]
    semantic_support: Literal["NOT_VERIFIED"] = "NOT_VERIFIED"
    execution_authorized: Literal[False] = False


def inspect_assessment(
    assessment: ClaimAssessment, catalog: Sequence[ScopedClaim], documents: Sequence[SourceDocument]
) -> AssessmentInspection:
    """Bind snapshots and quotations read-only; return disagreements, never execute."""
    assessment = ClaimAssessment.model_validate(assessment.model_dump())
    checked = _checked_catalog(catalog)
    if len(documents) > 1000:
        raise ValueError("source document count exceeds 1000")
    sources = [SourceDocument.model_validate(item.model_dump()) for item in documents]
    source_keys = [item.source.model_dump_json() for item in sources]
    if len(set(source_keys)) != len(source_keys):
        raise ValueError("duplicate supplied source identity")
    indexed = {item.claim_id: item for item in checked}
    issues: list[Text] = []
    if not any(item.source == assessment.context.current_source for item in sources):
        issues.append("current source identity is not supplied for inspection")
    quotations = [
        quote for operation in assessment.operations for quote in operation.support.citations
    ]
    quotations += [
        quote for item in assessment.no_change_evidence for quote in item.support.citations
    ]
    expected = [
        operation.expected_claim
        for operation in assessment.operations
        if operation.expected_claim is not None
    ]
    expected += [item.expected_claim for item in assessment.no_change_evidence]
    for snapshot in expected:
        if indexed.get(snapshot.claim_id) != snapshot:
            issues.append(f"expected snapshot mismatch: {snapshot.claim_id}")
        quotations.extend(snapshot.citations)
    diagnostics: list[CatalogDiagnostic] = []
    for operation in assessment.operations:
        if operation.proposed_claim is not None:
            quotations.extend(operation.proposed_claim.citations)
        if operation.proposed_claim is not None:
            compared = [
                claim
                for claim in checked
                if operation.expected_claim is None
                or claim.claim_id != operation.expected_claim.claim_id
            ]
            peers = [
                peer.proposed_claim
                for peer in assessment.operations
                if peer is not operation and peer.proposed_claim is not None
            ]
            # Separate lists retain catalog and peer provenance; no staged state mutation.
            candidates = inspect_candidate(operation.proposed_claim, compared)
            if peers:
                candidates += inspect_candidate(operation.proposed_claim, peers)
            diagnostics.extend(candidates)
            if any(item.kind != "NEW_CANDIDATE" for item in candidates):
                issues.append(
                    f"{operation.operation} requires unresolved catalog/peer review: "
                    f"{operation.proposed_claim.claim_id}"
                )
    for quote in quotations:
        source = next((item for item in sources if item.source == quote.source), None)
        field = (
            next(
                (
                    item
                    for item in source.fields
                    if item.field_path == quote.field_path and item.field_index == quote.field_index
                ),
                None,
            )
            if source is not None
            else None
        )
        if field is None or field.text[quote.start : quote.end] != quote.quote:
            issues.append(
                f"quotation binding failed: {quote.source.message_id}:"
                f"{quote.field_path}[{quote.field_index}]@{quote.start}:{quote.end}"
            )
    return AssessmentInspection(
        structurally_consistent=not issues, issues=issues, catalog_diagnostics=diagnostics
    )


class CompatibilityRow(ContractModel):
    contract: Identifier
    legacy_shape_accepted: StrictBool
    lossless_projection: Literal[False] = False
    executable_conversion: Literal[False] = False
    reason: Text


def compatibility_matrix() -> list[CompatibilityRow]:
    """Describe compatibility; never flatten scoped claims or call legacy executor."""
    return [
        CompatibilityRow(
            contract="legacy Claim/RevisionProposal",
            legacy_shape_accepted=True,
            reason="Legacy models remain unchanged and independently validated.",
        ),
        CompatibilityRow(
            contract="ScopedClaim -> legacy Claim",
            legacy_shape_accepted=False,
            reason="Projection loses geography, sub-entity, time, version and citations.",
        ),
        CompatibilityRow(
            contract="PRESERVE -> legacy NOOP",
            legacy_shape_accepted=False,
            reason="NOOP is executor inaction; PRESERVE asserts supported named no-change.",
        ),
        CompatibilityRow(
            contract="NOT_ASSESSED -> legacy NOOP",
            legacy_shape_accepted=False,
            reason="Non-assessment has no claim judgment or legacy semantic equivalent.",
        ),
        CompatibilityRow(
            contract="ADD/REPLACE/RETRACT/CONFIRM -> legacy operations",
            legacy_shape_accepted=False,
            reason="Names overlap; scope/support/expected snapshots lack lossless mapping.",
        ),
        CompatibilityRow(
            contract="DEFER -> legacy DEFER",
            legacy_shape_accepted=False,
            reason="Names overlap; context and provenance cannot be retained by old shape.",
        ),
    ]


class LegacyInspection(ContractModel):
    legacy_claim: Claim
    available_contract: Literal["legacy-unscoped"] = "legacy-unscoped"
    missing_dimensions: list[Identifier]
    upgraded_claim: Literal[None] = None
    execution_authorized: Literal[False] = False


def inspect_legacy_claim(claim: Claim) -> LegacyInspection:
    """Validate old data without guessing scope, migrating, or rewriting artifacts."""
    checked = Claim.model_validate(claim.model_dump())
    return LegacyInspection(
        legacy_claim=checked,
        missing_dimensions=[
            "geography",
            "affected_scope",
            "validity_periods",
            "source_family/provider/version/checksum",
            "indexed_field_citations",
            "context_gaps",
        ],
    )
