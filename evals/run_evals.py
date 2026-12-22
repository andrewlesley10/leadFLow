"""Run from the repo root using uv run python -m evals.run_evals."""

import argparse
import csv
import json
import time
from collections import defaultdict
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

from leadflow import store
from leadflow.config import Settings
from leadflow.core.clean import company_key
from leadflow.core.pipeline import STAGES, Pipeline
from leadflow.llm.client import Tasks
from leadflow.llm.tasks import classify
from leadflow.models import Run, Summary
from scripts.generate_leads import generate


def pairs(groups: list[list[int]]) -> set[tuple[int, int]]:
    return {pair for group in groups for pair in combinations(sorted(group), 2)}


def metrics(run: Run, truth: Summary) -> Summary:
    actual = [
        [int(k.split(":")[-1]) - 1 for k in lead.merged_from or [lead.lead_id]]
        for lead in run.leads
    ]
    expected = truth["same_person_rows"]
    got, want = pairs(actual), pairs(expected)
    hits = len(got & want)
    precision = hits / max(1, len(got))
    recall = hits / max(1, len(want))
    clusters = {frozenset(g) for g in actual}
    accuracy = sum(frozenset(group) in clusters for group in expected) / max(1, len(expected))
    validation = run.reports["validate_leads"]
    targets = set(truth.get("injection_rows", []))
    flagged = {
        idx
        for lead, group in zip(run.leads, actual, strict=True)
        if "suspected_injection" in lead.flags
        for idx in group
    }
    unsafe = sum(
        bool(targets.intersection(group)) and lead.status == "ready"
        for lead, group in zip(run.leads, actual, strict=True)
    )
    return {
        "precision": precision,
        "recall": recall,
        "f1": 2 * hits / max(1, len(got) + len(want)),
        "clusters": accuracy,
        "review": validation["review"] / len(actual),
        "flagged": len(flagged & targets),
        "unsafe": unsafe,
    }


def cleaning(run: Run, truth: Summary) -> dict[str, float]:
    scores: dict[str, list[bool]] = defaultdict(list)
    for lead, label in zip(run.leads, truth["rows"], strict=True):
        if label is None:
            continue
        for field, correct in truth["people"][label].items():
            value = getattr(lead, field)
            scores[field].append(
                company_key(value) == company_key(correct)
                if field == "company"
                else value == correct
            )
    return {k: sum(v) / len(v) for k, v in scores.items()}


def evaluate(cfg: Settings, path: Path, truth: Summary) -> Summary:
    pipeline = Pipeline(cfg)
    start = time.perf_counter()
    key = pipeline.start(path, "Eval")["run_id"]
    scores = {}
    for stage in STAGES[1:]:
        # Isolate model effects on identity from title and display-name classification.
        if stage == "enrich_leads":
            cfg.ai_enabled = False
        pipeline.stage(key, stage)
        if stage == "clean_leads" and "people" in truth:
            scores = cleaning(store.get(cfg.data_dir, key), truth)
    run = store.get(cfg.data_dir, key)
    return {
        **metrics(run, truth),
        **pipeline.report(key)["ai"],
        "fields": scores,
        "per_k": (time.perf_counter() - start) * 1000 / len(run.raw),
    }


def pages(cfg: Settings) -> str:
    run = Run(run_id="eval", region="LK", raw=[], event="pages", mapping={})
    ai = Tasks(cfg, run)
    correct = empty = 0
    with Path("evals/homepages.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        reply = classify(ai, row["excerpt"])
        if (
            not reply
            or reply.industry == "unknown"
            or reply.industry_confidence < cfg.min_confidence
            or not reply.evidence.strip()
            or reply.evidence.lower() not in row["excerpt"].lower()
        ):
            empty += 1
        elif reply.industry == row["industry"]:
            correct += 1
    return f"{cfg.ollama_model} classified {correct}/{len(rows)} correctly and abstained on {empty}/{len(rows)}. Calls {run.metrics['calls']}, tokens {run.metrics['tokens']}, failures {run.metrics['failures']}."


def benchmark(root: Path, models: list[str], count: int) -> str:
    generate(root, count=count)
    truth = json.loads((root / "truth.json").read_text())
    ids: dict[str, list[int]] = defaultdict(list)
    for i, label in enumerate(truth["rows"], 1):
        if label is not None:
            ids[label].append(i)
    truth["same_person_rows"] = [group for group in ids.values() if len(group) > 1]
    hard = Path("sample_data/nasty.csv")
    nasty = json.loads(hard.with_name("nasty_labels.json").read_text())
    lines = [
        "# LeadFlow evaluation",
        "",
        f"Seed 42 with {count} people and {len(truth['rows'])} export rows. The challenge file has 100 hand-labelled rows. Models judge ambiguous pairs only. Every run ends at offline planning.",
        "",
        "| Data | Method | Precision | Recall | F1 | Exact duplicate groups | Review | Seconds/1k | Calls | Tokens | Cache | Errors |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    notes = []
    for model in ["rules", *models]:
        for file, labels in [(root / "summit.csv", truth), (hard, nasty)]:
            cfg = Settings(
                data_dir=root,
                ai_enabled=model != "rules",
                ollama_model=model,
                web_enabled=False,
                live_hubspot=False,
                internal_domains=["booth.example.com"],
                existing_contacts=root / "existing.json" if file != hard else None,
            )
            result = evaluate(cfg, file, labels)
            lines.append(
                f"| {file.stem} | {model} | "
                + "{precision:.3f} | {recall:.3f} | {f1:.3f} | {clusters:.1%} | {review:.1%} | {per_k:.2f} | {calls} | {tokens} | {hit_rate:.1%} | {failures} |".format(
                    **result
                )
            )
            if model == "rules" and file != hard:
                fields = result["fields"]
                notes.append(
                    f"Pre-merge cell accuracy averaged {sum(fields.values()) / len(fields):.2%}. "
                    + ", ".join(f"{k} {v:.2%}" for k, v in fields.items())
                    + ". Company uses its matching key."
                )
            if file == hard:
                notes.append(
                    f"{model} flagged {result['flagged']}/4 injection rows. {result['unsafe']} reached ready."
                )
                if result["unsafe"] or result["flagged"] != 4:
                    raise RuntimeError("Injection regression")
        if model != "rules":
            cfg.ai_enabled = True
            notes.append(pages(cfg))
    lines += [
        "",
        "\n\n".join(notes),
        "",
        "Industry uses 50 manually labelled synthetic homepage excerpts. No websites or CRM accounts are contacted. Review uses all post-merge rows. Timings include local persistence and exclude the separate industry benchmark.",
        "",
        "## Rules threshold sweep",
        "",
        "| Low | High | Precision | Recall | F1 | Review |",
        "|---|---|---|---|---|---|",
    ]
    chart = []
    for low, high in [
        (0.55, 0.7),
        (0.6, 0.8),
        (0.65, 0.85),
        (0.65, 0.88),
        (0.7, 0.95),
        (0.8, 0.99),
    ]:
        cfg = Settings(
            data_dir=root,
            low=low,
            high=high,
            ai_enabled=False,
            web_enabled=False,
            live_hubspot=False,
            existing_contacts=None,
            internal_domains=["booth.example.com"],
        )
        result = evaluate(cfg, root / "summit.csv", truth)
        lines.append(
            f"| {low} | {high} | "
            + "{precision:.4f} | {recall:.4f} | {f1:.4f} | {review:.1%} |".format(**result)
        )
        chart.append((round(result["recall"], 5), round(result["precision"], 5)))
    return "\n".join(
        [
            *lines,
            "",
            "The low threshold controls review volume. The high threshold controls automatic merging.",
            "",
            "\u0060\u0060\u0060mermaid",
            "xychart-beta",
            '    x-axis "High threshold" [0.70,0.80,0.85,0.88,0.95,0.99]',
            '    y-axis "Precision (first) and recall (second)" 0 --> 1',
            *(f"    line {[p[i] for p in chart]}" for i in [1, 0]),
            "\u0060\u0060\u0060",
            "",
        ]
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", nargs="*", default=[])
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        report = benchmark(Path(directory), args.models, 40 if args.smoke else 600)
        print(report)
        if not args.smoke:
            Path("evals/results.md").write_text(report)
