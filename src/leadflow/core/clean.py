import re
import unicodedata

import phonenumbers
from email_validator import EmailNotValidError, validate_email

from leadflow.config import Settings
from leadflow.models import Lead, Run

EDITABLE = ("first_name", "last_name", "email", "phone_e164", "company", "job_title")
INJECTION = re.compile(
    r"ignore (?:all |any )?(?:previous|prior|above) instructions|disregard (?:the )?(?:system|previous) (?:prompt|instructions)|you are now|system prompt|\bact as\b|mark all leads|<\|im_start\|>",
    re.I,
)
PARTICLES = {"van", "von", "der", "de", "da", "del", "den", "la", "di"}
ROLES = {
    "admin",
    "hello",
    "sales",
    "support",
    "contact",
    "info",
    "team",
    "office",
    "help",
    "marketing",
    "noreply",
}


def tidy(value: str | None) -> str:
    return " ".join(unicodedata.normalize("NFKC", value or "").split())


def name(value: str) -> str:
    def word(s: str) -> str:
        if s.lower() in PARTICLES:
            return s.lower()
        return re.sub(r"^Mc([a-z])", lambda m: "Mc" + m[1].upper(), s.title())

    return " ".join(word(s) for s in tidy(value).split())


def company(value: str) -> str:
    return " ".join(
        s.upper()
        if s.lower().rstrip(".") in {"llc", "plc", "ibm", "ai", "it", "uk", "usa"}
        else s.title()
        if s.isupper() or s.islower()
        else s
        for s in tidy(value).split()
    )


def company_key(value: str | None) -> str:
    text = re.sub(r"[^\w]+", " ", tidy(value).casefold()).strip()
    return re.sub(
        r"(?:\s+(?:ltd|limited|inc|incorporated|llc|plc|corp|corporation|pvt|co))+$", "", text
    )


def title(value: str) -> str:
    words = {
        "sr": "Senior",
        "jr": "Junior",
        "mgr": "Manager",
        "eng": "Engineering",
        "swe": "Software Engineer",
        "vp": "VP",
        "ceo": "CEO",
        "cto": "CTO",
        "cfo": "CFO",
        "it": "IT",
        "of": "of",
        "and": "and",
    }
    return " ".join(words.get(s.lower().rstrip("."), s.title()) for s in tidy(value).split())


def email(value: str, cfg: Settings) -> str | None:
    local, sep, domain = tidy(value).lower().rpartition("@")
    try:
        return str(
            validate_email(
                local + sep + cfg.domain_typos.get(domain, domain), check_deliverability=False
            ).normalized
        )
    except EmailNotValidError:
        return None


def phone(value: str, region: str) -> str | None:
    try:
        number = phonenumbers.parse(value, region)
        if phonenumbers.is_valid_number(number):
            return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)
    except phonenumbers.NumberParseException:
        pass
    return None


def clean_row(run: Run, lead_id: str, data: dict[str, str], cfg: Settings) -> Lead:
    first, last = tidy(data.get("first_name")), tidy(data.get("last_name"))
    full = tidy(data.get("full_name"))
    if full and not (first and last):
        a, _, b = full.partition(" ")
        if "," in full:
            b, _, a = full.partition(",")
        first, last = first or a, last or b
        run.change(
            lead_id, "clean", "full_name", full, f"{first} {last}", "name.split", "Split full name"
        )
    address = email(data.get("email", ""), cfg)
    domain = address.split("@")[-1] if address else ""
    personal = domain in cfg.personal_domains
    number = phone(tidy(data.get("phone_e164")), run.region)
    lead = Lead(
        lead_id=lead_id,
        first_name=name(first) or None,
        last_name=name(last) or None,
        email=address,
        phone_e164=number,
        company=company(data.get("company", "")) or None,
        company_domain=None if personal else domain or None,
        is_personal_email=personal,
        job_title=title(data.get("job_title", "")) or None,
    )
    if tidy(data.get("email")) and not address:
        lead.flag("email_invalid")
    if tidy(data.get("phone_e164")) and not number:
        lead.flag("phone_invalid")
    if address and address.split("@")[0].split("+")[0] in ROLES:
        lead.flag("role_email")
    if INJECTION.search(tidy(" ".join(data.values()))):
        lead.flag("suspected_injection")
    if domain in cfg.internal_domains:
        lead.flag("internal_domain")
    if not (address or first or last) or any(
        v.lower() in {"test", "asdf", "test test", "dummy", "testing"}
        for v in (first, last, (address or "").split("@")[0])
    ):
        lead.flag("junk")
    if {"junk", "internal_domain"}.intersection(lead.flags):
        lead.status = "rejected"
    for field in (*EDITABLE, "company_domain", "is_personal_email", "flags", "status"):
        old = data.get(field) or None
        new = getattr(lead, field)
        if old != new and new not in (False, [], "pending"):
            rule = f"{field}.normalize"
            if (
                field == "email"
                and address
                and (old or "").lower().strip().partition("@")[2] != domain
            ):
                rule = "email.fix_domain_typo"
            run.change(
                lead_id, "clean", field, old, new, rule, "Validate and normalize source value"
            )
    return lead
