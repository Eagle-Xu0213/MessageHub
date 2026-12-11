"""Export only aggregate task counts for the local Mira sidebar."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile


def export_summary(database: Path, destination: Path, *, sample: bool = False) -> None:
    database_uri = database.resolve().as_uri() + "?mode=ro"
    if destination.resolve() == database.resolve():
        raise ValueError("The summary must use a separate file.")
    with closing(sqlite3.connect(database_uri, uri=True)) as conn:
        counts = dict(conn.execute(
            "SELECT status, count(*) FROM personal_tasks GROUP BY status"
        ))
    summary = {
        "version": 1,
        "sample": sample,
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "todo": sum(counts.get(status, 0) for status in ("pending", "accepted", "in_progress")),
        "review": counts.get("review", 0),
        "completed": counts.get("completed", 0),
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=destination.parent, delete=False
    ) as output:
        temporary = Path(output.name)
        try:
            json.dump(summary, output)
            output.close()
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sample", action="store_true", help="Label a synthetic snapshot.")
    args = parser.parse_args()
    export_summary(args.db, args.output, sample=args.sample)
