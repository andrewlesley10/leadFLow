from functools import lru_cache
from pathlib import Path
from typing import Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

COLUMNS = {
    "email": ["e-mail", "email address", "work email", "e-mail address", "business email"],
    "phone_e164": ["phone", "phone number", "mobile", "mobile number", "tel", "telephone"],
    "first_name": ["first name", "firstname", "given name", "forename"],
    "last_name": ["last name", "lastname", "surname", "family name"],
    "full_name": ["full name", "name", "contact name", "attendee"],
    "company": ["company name", "organization", "organisation", "employer", "business"],
    "job_title": ["job title", "position", "title", "role", "designation"],
}
PROPERTIES = {
    "email": "email",
    "first_name": "firstname",
    "last_name": "lastname",
    "phone_e164": "phone",
    "job_title": "jobtitle",
    "company": "company",
    "company_domain": "website",
    "industry": "leadflow_industry",
    "company_size": "leadflow_company_size",
    "seniority": "leadflow_seniority",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="LEADFLOW_",
        extra="ignore",
        populate_by_name=True,
    )

    # Paths
    data_dir: Path = Path(".leadflow")

    # HubSpot
    hubspot_service_key: SecretStr | None = Field(default=None, alias="HUBSPOT_SERVICE_KEY")
    hubspot_base_url: str = "https://api.hubapi.com"

    # LLM
    ollama_model: str = "qwen2.5:3b"
    ollama_host: str = "http://localhost:11434"

    # Cleaning
    default_phone_region: str = "LK"

    input_dir: Path = Path()
    ai_enabled: bool = False
    web_enabled: bool = False
    live_hubspot: bool = False
    existing_contacts: Path | None = None
    internal_domains: list[str] = []
    personal_domains: list[str] = [
        "gmail.com",
        "yahoo.com",
        "hotmail.com",
        "outlook.com",
        "icloud.com",
        "proton.me",
        "protonmail.com",
        "aol.com",
    ]
    domain_typos: dict[str, str] = {
        "gmial.com": "gmail.com",
        "gmai.com": "gmail.com",
        "gmal.com": "gmail.com",
        "yaho.com": "yahoo.com",
    }
    allow_role_emails: bool = False
    columns: dict[str, list[str]] = COLUMNS
    header_threshold: float = Field(default=85, ge=0, le=100)
    high: float = Field(default=0.95, ge=0, le=1)
    low: float = Field(default=0.70, ge=0, le=1)
    weights: dict[str, float] = {
        "name": 0.46,
        "local": 0.18,
        "company": 0.16,
        "domain": 0.1,
        "phone": 0.1,
    }
    max_cluster: int = Field(default=5, ge=2)
    min_confidence: float = Field(default=0.85, ge=0, le=1)
    properties: dict[str, str] = PROPERTIES

    @model_validator(mode="after")
    def check(self) -> Self:
        if (
            self.low >= self.high
            or set(self.weights) != {"name", "local", "company", "domain", "phone"}
            or min(self.weights.values()) < 0
            or not 0.999 < sum(self.weights.values()) < 1.001
        ):
            raise ValueError("Check thresholds and scoring weights")
        if (
            self.properties.get("email") != "email"
            or not self.properties.items() <= PROPERTIES.items()
        ):
            raise ValueError("Unsafe HubSpot field mapping")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
