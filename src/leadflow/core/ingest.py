import csv
import hashlib
import io
import re
from pathlib import Path

from charset_normalizer import from_bytes
from openpyxl import load_workbook
from rapidfuzz import fuzz, process

from leadflow.config import Settings
from leadflow.models import RawLead, Summary


def read_file(path: Path) -> tuple[list[str], list[RawLead]]:
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()[:20]
    if path.suffix.lower() == ".xlsx":
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
        try:
            rows = [
                [str(c) if c is not None else "" for c in row] for row in book.worksheets[0].values
            ]
        finally:
            book.close()
    elif path.suffix.lower() == ".csv":
        try:
            text = data.decode(
                "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
            )
        except UnicodeDecodeError:
            best = from_bytes(data).best()
            if best is None:
                raise ValueError("Cannot detect CSV encoding") from None
            text = str(best)
        try:
            dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
            rows = list(csv.reader(io.StringIO(text, newline=""), dialect))
        except csv.Error:
            rows = list(csv.reader(io.StringIO(text, newline="")))
    else:
        raise ValueError("Use a .csv or .xlsx file")
    if not rows or not rows[0]:
        raise ValueError("Missing header row")
    headers = rows[0]
    if len(set(headers)) != len(headers) or any(len(row) > len(headers) for row in rows[1:]):
        raise ValueError("Duplicate headers or extra cells. Check the file layout.")
    return headers, [
        RawLead(
            row_id=f"{digest}:{i}",
            data=dict(zip(headers, row + [""] * (len(headers) - len(row)), strict=True)),
        )
        for i, row in enumerate(rows[1:], 2)
    ]


def key(value: str) -> str:
    return re.sub(r"[^\w]|_", "", value.casefold())


def map_columns(
    headers: list[str], settings: Settings, overrides: dict[str, str] | None = None
) -> tuple[dict[str, str], Summary]:
    aliases = {
        key(alias): name for name, items in settings.columns.items() for alias in [name, *items]
    }
    mapping = dict(overrides or {})
    if (
        set(mapping) - set(headers)
        or set(mapping.values()) - set(settings.columns)
        or len(set(mapping.values())) != len(mapping)
    ):
        raise ValueError("Check your header mapping. Use each source and target once.")
    report: Summary = {
        h: {"method": "manual", "field": f, "confidence": 1} for h, f in mapping.items()
    }
    matches = []
    for h in headers:
        if h not in mapping:
            hit = process.extractOne(
                key(h), aliases.keys(), scorer=fuzz.ratio, score_cutoff=settings.header_threshold
            )
            if hit:
                matches.append((h, aliases[hit[0]], hit[1]))
    for h, f, score in sorted(matches, key=lambda x: -x[2]):
        if f not in mapping.values():
            mapping[h] = f
            report[h] = {
                "method": "exact" if score == 100 else "fuzzy",
                "field": f,
                "confidence": score / 100,
            }
    for h in headers:
        report.setdefault(h, {"method": "ignored"})
    return mapping, report
