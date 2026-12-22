from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, EmailStr, Field

type Summary = dict[str, Any]
type Industry = Literal[
    "technology",
    "finance",
    "education",
    "healthcare",
    "retail",
    "manufacturing",
    "other",
    "unknown",
]
type Size = Literal["1-10", "11-50", "51-200", "201-1000", "1001+", "unknown"]
type Seniority = Literal["individual", "manager", "director", "vp", "executive", "unknown"]
type Function = Literal[
    "engineering", "sales", "marketing", "operations", "finance", "other", "unknown"
]


class Source(StrEnum):
    RULE = "rule"
    HUMAN = "human"
    LLM = "llm"


class RawLead(BaseModel):
    row_id: str
    data: dict[str, str | None]


class Lead(BaseModel):
    lead_id: str
    first_name: str | None = None
    last_name: str | None = None
    email: EmailStr | None = None
    phone_e164: str | None = None
    company: str | None = None
    company_domain: str | None = None
    job_title: str | None = None
    seniority: Seniority | None = None
    function: Function | None = None
    industry: Industry | None = None
    company_size: Size | None = None
    is_personal_email: bool = False
    merged_from: list[str] = []
    flags: list[str] = []
    peers: list[str] = []
    status: Literal["pending", "ready", "review", "rejected"] = "pending"

    def flag(self, *flags: str) -> None:
        self.flags = list(dict.fromkeys(self.flags + list(flags)))


class Change(BaseModel):
    run_id: str
    lead_id: str
    stage: str
    field: str
    old: str | None
    new: str | None
    source: Source = Source.RULE
    rule_or_task: str
    reason: str
    confidence: float = Field(default=1, ge=0, le=1)
    model: str | None = None
    prompt_version: str | None = None


class Action(BaseModel):
    lead_id: str
    action: Literal["create", "update", "skip"]
    email: str
    record_id: str | None = None
    properties: dict[str, str]
    before: dict[str, str | None] = {}


class Run(BaseModel):
    run_id: str
    event: str
    region: str
    raw: list[RawLead]
    mapping: dict[str, str]
    reports: dict[str, Summary] = {}
    leads: list[Lead] = []
    groups: list[list[str]] = []
    actions: list[Action] = []
    plan_hash: str = ""
    approval: str = ""
    offline: bool = True
    metrics: Summary = {"calls": 0, "tokens": 0, "hits": 0, "failures": 0, "seconds": 0.0}
    changes: list[Change] = Field(default_factory=list, exclude=True)

    def change(
        self,
        lead_id: str,
        stage: str,
        field: str,
        old: object,
        new: object,
        rule: str,
        reason: str,
        source: Source = Source.RULE,
        **metadata: Any,
    ) -> None:
        self.changes.append(
            Change(
                run_id=self.run_id,
                lead_id=lead_id,
                stage=stage,
                field=field,
                old=None if old is None else str(old),
                new=None if new is None else str(new),
                rule_or_task=rule,
                reason=reason,
                source=source,
                **metadata,
            )
        )
