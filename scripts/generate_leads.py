"""Write synthetic exports, identity labels, and an overlapping CRM fixture."""

import argparse
import csv
import json
import random
import re
from dataclasses import dataclass
from pathlib import Path

from faker import Faker


@dataclass(frozen=True)
class Rates:
    duplicates: float = 0.25
    invalid_email: float = 0.025
    invalid_phone: float = 0.025
    role: float = 0.01
    junk: float = 0.02


FIELDS = ("first_name", "last_name", "company", "email", "phone_e164", "job_title")


def generate(output: Path, count: int = 600, seed: int = 42, rates: Rates = Rates()) -> None:
    rng = random.Random(seed)  # noqa: S311
    fake = Faker("en_US")
    fake.seed_instance(seed)
    output.mkdir(parents=True, exist_ok=True)
    truth = {}
    existing = []
    rows: list[tuple[str | None, list[str]]] = []
    duplicates = set(rng.sample(range(count), round(count * rates.duplicates)))
    companies = [
        re.sub("[^A-Za-z]", "", fake.company().split()[0]).title()
        for _ in range(max(10, count // 6))
    ]
    for i in range(count):
        first, last = fake.first_name(), fake.last_name()
        co = companies[i % len(companies)]
        domain = f"{co.lower()}{i % len(companies)}.example.com"
        local = re.sub("[^a-z0-9.]", "", f"{first}.{last}{i}".lower())
        address = f"{local}@{domain}"
        phone = f"+9477{1000000 + i}"
        job = rng.choice(
            [
                "Senior Software Engineer",
                "Engineering Manager",
                "VP of Engineering",
                "Sales Manager",
            ]
        )
        true = [first, last, co, address, phone, job]
        truth[str(i)] = dict(zip(FIELDS, true, strict=True))
        if i % 5 == 0:
            existing.append(
                {
                    "id": str(1000 + i),
                    "properties": {
                        "email": address,
                        "firstname": first,
                        "lastname": last,
                        "company": co,
                        "hs_lead_status": "OPEN",
                    },
                }
            )
        for j in range(1 + (rng.randint(1, 2) if i in duplicates else 0)):
            given, surname, org, work, tel, title = true
            if j:
                variant = rng.randrange(5)
                if variant == 0:
                    given, surname = surname, given
                elif variant == 1:
                    given = given[:-1]
                elif variant == 2:
                    given = {"Robert": "Bob", "Elizabeth": "Liz", "William": "Bill"}.get(
                        given, given[:3]
                    )
                elif variant == 3:
                    work = f"{local}@" + rng.choice(["gmail.com", "gmial.com"])
                else:
                    work = ""
            if rng.random() < rates.invalid_email:
                work = work.replace("@", "")
            elif rng.random() < rates.role:
                work = f"info@{domain}"
            if rng.random() < rates.invalid_phone:
                tel = "12x"
            elif rng.random() < 0.65:
                tel = f"0{phone[3:5]} {phone[5:8]} {phone[8:]}"
            if rng.random() < 0.25:
                org = rng.choice([co.upper(), co + " Inc.", co + " Corporation", ""])
            title = (
                title.replace(
                    "Senior Software Engineer", rng.choice(["Sr. Software Engineer", "Senior SWE"])
                )
                .replace("Engineering", "Eng")
                .replace("Manager", "Mgr")
            )
            rows.append((str(i), [given.upper(), surname.lower(), org, work.upper(), tel, title]))
    for i in range(round(rates.junk * count)):
        rows.append(
            (
                None,
                [
                    ["test", "test", "", "", "", ""],
                    ["asdf", "", "", "", "", ""],
                    ["", "", "", "", "", ""],
                    ["Staff", "One", "", "staff@booth.example.com", "", ""],
                ][i % 4],
            )
        )
    rng.shuffle(rows)
    columns = [
        rng.choice(items)
        for items in [
            ("First name", "Given Name"),
            ("Surname", "Last name"),
            ("Employer", "Company"),
            ("E-mail", "Work email"),
            ("Mobile", "Phone"),
            ("Job title", "Position"),
        ]
    ]
    order = rng.sample(range(6), 6)
    with (output / "summit.csv").open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        for row in [columns, *(r for _, r in rows)]:
            writer.writerow([row[k] for k in order])
    (output / "truth.json").write_text(
        json.dumps({"people": truth, "rows": [i for i, _ in rows]}, indent=2) + "\n"
    )
    (output / "existing.json").write_text(json.dumps(existing, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("sample_data"))
    parser.add_argument("--count", type=int, default=600)
    parser.add_argument("--seed", type=int, default=42)
    for field, default in vars(Rates()).items():
        parser.add_argument("--" + field.replace("_", "-"), type=float, default=default)
    args = vars(parser.parse_args())
    generate(args.pop("output"), args.pop("count"), args.pop("seed"), Rates(**args))
