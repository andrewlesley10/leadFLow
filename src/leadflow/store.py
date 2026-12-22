import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from leadflow.models import Run, Summary


def folder(root: Path, run_id: str) -> Path:
    if not re.fullmatch("[a-f0-9]{32}", run_id):
        raise ValueError("Invalid run ID")
    return root / "runs" / run_id


def connect(root: Path) -> sqlite3.Connection:
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(root / "runs.sqlite3", timeout=30)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, state TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS audit(run TEXT, item TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS by_run ON audit(run);
    """)
    return db


def load(db: sqlite3.Connection, run_id: str) -> Run:
    row = db.execute("SELECT state FROM runs WHERE id=?", (run_id,)).fetchone()
    if not row:
        raise ValueError("Unknown run. Call start_run first.")
    return Run.model_validate_json(row[0])


def get(root: Path, run_id: str) -> Run:
    with closing(connect(root)) as db:
        return load(db, run_id)


@contextmanager
def edit(root: Path, target: str | Run) -> Iterator[Run]:
    with closing(connect(root)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        run = load(db, target) if isinstance(target, str) else target
        directory = folder(root, run.run_id)
        directory.mkdir(parents=True, exist_ok=True)
        yield run
        db.execute("INSERT OR REPLACE INTO runs VALUES (?,?)", (run.run_id, run.model_dump_json()))
        db.executemany(
            "INSERT INTO audit VALUES (?,?)",
            [(run.run_id, c.model_dump_json()) for c in run.changes],
        )
        db.commit()
        db.execute("BEGIN IMMEDIATE")
        # SQLite owns the journal. Catch up the JSONL mirror even after a crash.
        path = directory / "audit.jsonl"
        with path.open("a+", encoding="utf8") as out:
            out.seek(0)
            offset = sum(1 for _ in out)
            for row in db.execute(
                "SELECT item FROM audit WHERE run=? ORDER BY rowid LIMIT -1 OFFSET ?",
                (run.run_id, offset),
            ):
                out.write(row[0] + "\n")
        run.changes.clear()


def explain(root: Path, lead_id: str, run_id: str | None = None) -> list[Summary]:
    found = []
    with closing(connect(root)) as db:
        for (state,) in db.execute(
            "SELECT state FROM runs WHERE ? IS NULL OR id=?", (run_id, run_id)
        ):
            run = Run.model_validate_json(state)
            for lead in run.leads:
                ids = {lead.lead_id, *lead.merged_from}
                if lead_id in ids:
                    history = [
                        json.loads(row[0])
                        for row in db.execute(
                            "SELECT item FROM audit WHERE run=? ORDER BY rowid", (run.run_id,)
                        )
                    ]
                    found.append(
                        {
                            "run_id": run.run_id,
                            "lead": lead.model_dump(),
                            "raw": [r.model_dump() for r in run.raw if r.row_id in ids],
                            "changes": [c for c in history if c["lead_id"] in ids],
                        }
                    )
    if not found:
        raise ValueError("No matching lead. Run clean_leads first.")
    return found
