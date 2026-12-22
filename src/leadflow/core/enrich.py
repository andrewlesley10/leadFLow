import hashlib
import ipaddress
import re
import socket
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from leadflow.core.clean import INJECTION, company_key, tidy
from leadflow.llm import tasks
from leadflow.llm.client import Tasks
from leadflow.models import Lead, Source


def public_ip(domain: str) -> str:
    if not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", domain) or domain.endswith(
        (".local", ".internal", ".localhost", ".example", ".test", ".invalid", ".example.com")
    ):
        raise ValueError("Invalid or reserved domain")
    addresses = [
        ipaddress.ip_address(str(entry[4][0]))
        for entry in socket.getaddrinfo(domain, 443, type=socket.SOCK_STREAM)
    ]
    if not addresses or any(not addr.is_global or addr.is_multicast for addr in addresses):
        raise ValueError("Non-public destination")
    addr = addresses[0]
    return f"[{addr}]" if addr.version == 6 else str(addr)


def extract(html: bytes) -> str:
    soup = BeautifulSoup(html, "html.parser")
    meta = soup.find("meta", attrs={"name": "description"})
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    return tidy(f"{meta.get('content', '') if meta else ''} {soup.get_text(' ', strip=True)}")[
        :3000
    ]


def homepage(domain: str, root: Path) -> str:
    cache = root / "cache" / "web"
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / hashlib.sha256(domain.encode()).hexdigest()
    if path.exists():
        return path.read_text()
    try:
        ip = public_ip(domain)
        # Connect to the vetted IP and retain the original host for TLS verification.
        with (
            httpx.Client(timeout=5, trust_env=False, follow_redirects=False) as client,
            client.stream(
                "GET",
                f"https://{ip}/",
                headers={
                    "Host": domain,
                    "User-Agent": "LeadFlow/1.0 (+contact enrichment)",
                    "Accept-Encoding": "identity",
                },
                extensions={"sni_hostname": domain},
            ) as response,
        ):
            if (
                response.status_code != 200
                or "text/html" not in response.headers.get("content-type", "")
                or response.headers.get("content-encoding", "identity") != "identity"
            ):
                return ""
            raw = bytearray()
            for chunk in response.iter_bytes(chunk_size=16384):
                raw.extend(chunk)
                if len(raw) > 500_000:
                    return ""
        page = extract(bytes(raw))
        path.write_text(page)
        return page
    except (ValueError, OSError, httpx.HTTPError):
        return ""


def enrich(lead: Lead, ai: Tasks, pages: dict[str, str]) -> None:
    cfg = ai.cfg
    if lead.status == "rejected" or "suspected_injection" in lead.flags:
        return

    def apply(field: str, value: str, confidence: float, task: str, reason: str) -> None:
        if confidence < cfg.min_confidence or value == "unknown":
            lead.flag(f"{field}_low_confidence")
            return
        ai.run.change(
            lead.lead_id,
            "enrich",
            field,
            getattr(lead, field),
            value,
            task,
            reason,
            Source.LLM,
            confidence=confidence,
            prompt_version="v1",
            model=cfg.ollama_model,
        )
        setattr(lead, field, value)

    if lead.job_title and cfg.ai_enabled:
        job = tasks.standardize(ai, lead.job_title)
        if job:
            apply("seniority", job.seniority, job.confidence, "title", "Title classification")
            apply("function", job.function, job.confidence, "title", "Title classification")
        else:
            lead.flag("title_unavailable")
    domain = lead.company_domain
    if not domain:
        return
    if lead.company and cfg.ai_enabled:
        display = tasks.normalize(ai, lead.company, domain)
        if (
            display
            and display.display.casefold() == lead.company.casefold()
            and company_key(display.display)
        ):
            apply("company", display.display, display.confidence, "company", "Display casing")
        else:
            lead.flag("company_uncertain")
    if not cfg.web_enabled:
        return
    if domain not in pages:
        pages[domain] = homepage(domain, cfg.data_dir)
    page = pages[domain]
    if not page:
        lead.flag("homepage_unavailable")
    elif INJECTION.search(page):
        lead.flag("suspected_injection")
    elif cfg.ai_enabled:
        result = tasks.classify(ai, page)
        if result and result.evidence.strip() and result.evidence.casefold() in page.casefold():
            apply("industry", result.industry, result.industry_confidence, "page", result.evidence)
            count = re.search(
                r"([\d,]+)\s+(?:employees|people|staff|team members)", result.evidence, re.I
            )
            if count and count[1].replace(",", "").isdigit():
                n = int(count[1].replace(",", ""))
                bucket = next(
                    (
                        label
                        for limit, label in [
                            (10, "1-10"),
                            (50, "11-50"),
                            (200, "51-200"),
                            (1000, "201-1000"),
                        ]
                        if n <= limit
                    ),
                    "1001+",
                )
                if n and result.size == bucket:
                    apply(
                        "company_size", result.size, result.size_confidence, "page", result.evidence
                    )
                else:
                    lead.flag("size_unverified")
            else:
                lead.flag("size_unverified")
        else:
            lead.flag("industry_unverified")
