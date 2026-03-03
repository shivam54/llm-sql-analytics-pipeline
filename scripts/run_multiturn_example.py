# Demo script for multi-turn: ask something, then a follow-up with the same session_id.
# Turn 2 gets the previous question/SQL/result so the model can e.g. filter by "males only".
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.pipeline import AnalyticsPipeline
from scripts.gaming_csv_to_db import csv_to_sqlite
from scripts.gaming_csv_to_db import DEFAULT_CSV_PATH, DEFAULT_DB_PATH, DEFAULT_TABLE_NAME


def ensure_db() -> Path:
    """Create the gaming DB from CSV if it's missing."""
    if not DEFAULT_DB_PATH.exists():
        csv_to_sqlite(DEFAULT_CSV_PATH, DEFAULT_DB_PATH, DEFAULT_TABLE_NAME, if_exists="replace")
    return DEFAULT_DB_PATH


def main() -> None:
    ensure_db()
    pipeline = AnalyticsPipeline(db_path=DEFAULT_DB_PATH)
    session_id = "multiturn-demo"

    # first ask
    q1 = "What is the addiction level distribution by gender?"
    print("--- Turn 1 ---")
    print(f"Q: {q1}\n")
    r1 = pipeline.run(q1, session_id=session_id)
    print(f"Status: {r1.status}")
    if r1.sql:
        print(f"SQL: {r1.sql[:120]}...")
    print(f"Answer: {(r1.answer or '')[:200]}...")
    print()

    # same session_id = follow-up; pipeline feeds turn 1 context into the next SQL
    q2 = "What about males only?"
    print("--- Turn 2 (follow-up) ---")
    print(f"Q: {q2}\n")
    r2 = pipeline.run(q2, session_id=session_id)
    print(f"Status: {r2.status}")
    if r2.sql:
        print(f"SQL: {r2.sql[:120]}...")
    print(f"Answer: {(r2.answer or '')[:200]}...")
    print()

    print("Done. Both turns used session_id=%r so turn 2 had access to turn 1 context." % session_id)


if __name__ == "__main__":
    main()
    sys.exit(0)
