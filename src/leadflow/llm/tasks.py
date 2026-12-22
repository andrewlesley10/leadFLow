from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from leadflow.llm.client import Tasks
from leadflow.models import Function, Industry, Lead, Seniority, Size


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confidence: float = Field(ge=0, le=1)


class Header(Answer):
    field: Literal[
        "first_name",
        "last_name",
        "email",
        "phone_e164",
        "company",
        "job_title",
        "full_name",
        "unknown",
    ]


class Verdict(Answer):
    decision: Literal["same", "different", "unsure"]
    reason: str = Field(max_length=300)


class Company(Answer):
    display: str = Field(max_length=120)


class Job(Answer):
    seniority: Seniority
    function: Function


class Page(BaseModel):
    model_config = ConfigDict(extra="forbid")
    industry: Industry
    industry_confidence: float = Field(ge=0, le=1)
    size: Size
    size_confidence: float = Field(ge=0, le=1)
    evidence: str = Field(max_length=300)


def judge(tasks: Tasks, a: Lead, b: Lead) -> Verdict | None:
    pair = [
        lead.model_dump(
            include={"first_name", "last_name", "company", "company_domain", "job_title"}
        )
        for lead in (a, b)
    ]
    return tasks.ask(
        "judge",
        {"pair": pair, "phone_match": bool(a.phone_e164 and a.phone_e164 == b.phone_e164)},
        Verdict,
    )


def suggest(tasks: Tasks, header: str, samples: list[str | None]) -> Header | None:
    return tasks.ask("header", [header, samples[:5]], Header)


def normalize(tasks: Tasks, company: str, domain: str) -> Company | None:
    return tasks.ask("company", [company, domain], Company)


def standardize(tasks: Tasks, title: str) -> Job | None:
    return tasks.ask("title", title, Job)


def classify(tasks: Tasks, page: str) -> Page | None:
    return tasks.ask("page", page, Page)
