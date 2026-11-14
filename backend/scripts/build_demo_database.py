"""Create an isolated SQLite database from the one-month demo fixture.

Run from the repository root:
    python backend/scripts/build_demo_database.py
    python backend/run.py --data data/demo_month --port 8766

The script never opens or overwrites the normal LifeGraph data directory.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from lifegraph import db, repo  # noqa: E402
from lifegraph.config import Config  # noqa: E402

FIXTURE = ROOT / "data" / "demo" / "lifegraph-month-demo.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build an isolated LifeGraph demo database")
    parser.add_argument(
        "--output",
        default=str(ROOT / "data" / "demo_month"),
        help="dedicated data directory (default: data/demo_month)",
    )
    args = parser.parse_args()

    output = Path(args.output).expanduser().resolve()
    cfg = Config(output)
    if cfg.db_path.exists():
        raise SystemExit(
            f"Database already exists: {cfg.db_path}\n"
            "Choose another --output directory. The existing database was not changed."
        )

    state = json.loads(FIXTURE.read_text(encoding="utf-8"))
    db.migrate(cfg)
    with db.session(cfg) as conn:
        stats = repo.replace_all(conn, state)

    with db.reader(cfg) as conn:
        counts = repo.counts(conn)
        version = db.schema_version(conn)

    print("LifeGraph demo database created.")
    print(f"Data directory: {output}")
    print(f"Database:       {cfg.db_path}")
    print(f"Schema version: {version}")
    print(f"Nodes:          {counts['nodes']}")
    print(f"Edges:          {counts['edges']}")
    print(f"Checks:         {counts['checks']}")
    print(f"Metric values:  {counts['metricValues']}")
    print(f"Journal:        {counts['journal']}")
    print(f"Skipped edges:  {stats['skippedEdges']}")
    print("This is synthetic test data; your regular LifeGraph database was not touched.")


if __name__ == "__main__":
    main()
