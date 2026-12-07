"""Small operational I/O contracts; no model output can authorize execution."""

from typing import Literal, Self
from urllib.parse import urlparse

from pydantic import AwareDatetime, Field, StrictBool, model_validator

from saferev.claim_contract import Checksum, ContractModel
from saferev.research_contract import digest

Family = Literal["NWS", "IPAWS", "GTFS", "WZDX"]
Lifecycle = Literal["ALERT", "UPDATE", "CANCEL", "SNAPSHOT"]
Status = Literal["PENDING", "RUNNING", "APPLIED", "PRESERVED", "DEFERRED", "REJECTED", "FAILED"]
FAMILIES: tuple[Family, ...] = ("NWS", "IPAWS", "GTFS", "WZDX")
FIELDS: dict[Family, tuple[str, ...]] = {
    "NWS": ("event", "severity", "urgency", "certainty", "effective", "expires"),
    "IPAWS": ("event", "severity", "urgency", "certainty", "effective", "expires"),
    "GTFS": ("cause", "effect", "active_period"),
    "WZDX": ("vehicle_impact", "event_status", "start_date", "end_date"),
}


class Observation(ContractModel):
    version: Literal["operational-observation-v1"] = "operational-observation-v1"
    family: Family
    provider: str = Field(min_length=1, max_length=500)
    native_id: str = Field(min_length=1, max_length=500)
    native_key: Checksum
    scope: dict[str, str] = Field(max_length=10)
    fields: dict[str, str] = Field(max_length=10)
    lifecycle: Lifecycle
    predecessors: list[Checksum] = Field(default_factory=list, max_length=100)
    blockers: list[str] = Field(default_factory=list, max_length=20)
    headline: str = Field(max_length=1000)
    source_url: str = Field(min_length=1, max_length=2000)
    source_time: AwareDatetime
    collected_at: AwareDatetime
    raw_sha256: Checksum
    archived: StrictBool
    material: Literal["AUTHORED", "OPERATIONAL_CAPTURE"]

    @model_validator(mode="after")
    def core_fields(self) -> Self:
        if set(self.fields) - set(FIELDS[self.family]):
            raise ValueError("Unsupported operational core field")
        if any(not value or len(value) > 10_000 for value in self.fields.values()):
            raise ValueError("Missing or oversized field value")
        if any(not value or len(value) > 20_000 for value in self.scope.values()):
            raise ValueError("Missing or oversized scope value")
        if self.family == "IPAWS" and not self.archived:
            raise ValueError("IPAWS connector is the delayed archive")
        if self.collected_at < self.source_time and self.material == "AUTHORED":
            raise ValueError("Authored source cannot postdate collection")
        return self

    def content_sha256(self) -> str:
        """Exclude feed clock, local path and prose outside the declared domain."""
        return digest(
            {
                "family": self.family,
                "provider": self.provider,
                "native_id": self.native_id,
                "scope": self.scope,
                "fields": self.fields,
                "lifecycle": self.lifecycle,
                "predecessors": self.predecessors,
                "blockers": self.blockers,
            }
        )


class Annotation(ContractModel):
    changed: list[str] = Field(default_factory=list, max_length=10)
    preserved: list[str] = Field(default_factory=list, max_length=10)
    deferred: list[str] = Field(default_factory=list, max_length=10)
    reason: str = Field(min_length=1, max_length=400)

    @model_validator(mode="after")
    def partition(self) -> Self:
        fields = self.changed + self.preserved + self.deferred
        if len(fields) != len(set(fields)):
            raise ValueError("Each field must receive exactly one judgment")
        return self


class Verification(ContractModel):
    annotation_sha256: Checksum
    verdict: Literal["SUPPORTED", "UNSUPPORTED", "UNCERTAIN"]
    reason: str = Field(min_length=1, max_length=400)


class WorkItem(ContractModel):
    job_id: Checksum
    entity_key: Checksum
    observation: Observation
    prior: dict[str, str]
    prior_sha256: Checksum
    prior_scope: dict[str, str] | None = None
    blockers: list[str]
    lease: str = Field(min_length=1, max_length=100)


class PublishedRecord(ContractModel):
    job_id: Checksum
    entity_key: Checksum
    family: Family
    native_id: str
    lifecycle: Lifecycle
    headline: str
    source_url: str
    source_time: AwareDatetime
    collected_at: AwareDatetime
    analyzed_at: AwareDatetime | None
    archived: StrictBool
    material: Literal["AUTHORED", "OPERATIONAL_CAPTURE"]
    status: Status
    scope: dict[str, str]
    source_fields: dict[str, str]
    prior: dict[str, str]
    recorded: dict[str, str]
    changed: list[str]
    preserved: list[str]
    deferred: list[str]
    reason: str
    verification: Literal["SUPPORTED", "UNSUPPORTED", "UNCERTAIN"] | None
    verification_reason: str | None

    @model_validator(mode="after")
    def public_url(self) -> Self:
        url = urlparse(self.source_url)
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise ValueError("Public source link must be HTTPS without credentials")
        return self


class PublicSnapshot(ContractModel):
    version: Literal["operational-public-v1"] = "operational-public-v1"
    generated_at: AwareDatetime
    records: list[PublishedRecord] = Field(default_factory=list, max_length=1000)
    total_records: int = Field(default=0, ge=0)
    qualification: Literal["NOT_QUALIFIED", "QUALIFIED"] = "NOT_QUALIFIED"
    study_status: Literal["NOT_RUN", "RESULTS_PUBLISHED"] = "NOT_RUN"

    @model_validator(mode="after")
    def coverage(self) -> Self:
        if self.total_records < len(self.records):
            raise ValueError("Public projection cannot undercount retained versions")
        return self
