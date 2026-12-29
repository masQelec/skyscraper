#!/usr/bin/env python3

"""Persistent incremental GamingCloud editorial planner."""

import argparse
import json
import re
import sqlite3
import time
import uuid

from collections import Counter
from pathlib import Path, PurePosixPath


SHA = re.compile(r"[a-f0-9]{64}")
GAME_ID = re.compile(r"gc-[a-f0-9]{32}")
PLATFORM = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    gc_id TEXT PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    platform TEXT NOT NULL,
    resource_revision TEXT NOT NULL,
    generation TEXT NOT NULL,
    processed_revision TEXT,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS jobs_status
ON jobs(status, platform);
"""


def load_mapping(path):
    if path.stat().st_size > 32 * 1024**2:
        raise ValueError("Oversized inventory")

    mapping = json.loads(path.read_text(encoding="utf-8"))

    if set(mapping) != {"library", "generation", "games"}:
        raise ValueError("Invalid mapping structure")

    uuid.UUID(mapping["library"])

    if not SHA.fullmatch(mapping["generation"]):
        raise ValueError("Invalid generation")

    if not isinstance(mapping["games"], dict):
        raise ValueError("Invalid games")

    if len(mapping["games"]) > 85000:
        raise ValueError("Inventory limit exceeded")

    identities = set()

    for path, row in mapping["games"].items():
        parsed = PurePosixPath(path)

        if (
            parsed.is_absolute()
            or parsed.as_posix() != path
            or ".." in parsed.parts
            or "\\" in path
            or any(ord(ch) < 32 for ch in path)
            or len(parsed.parts) < 3
        ):
            raise ValueError("Invalid resource path")

        if set(row) != {"gc_id", "resource_revision"}:
            raise ValueError("Invalid resource row")

        identity = row["gc_id"]

        if (
            not GAME_ID.fullmatch(identity)
            or identity in identities
            or not SHA.fullmatch(row["resource_revision"])
        ):
            raise ValueError("Invalid resource identity")

        identities.add(identity)

        if parsed.parts[0] == "roms":
            if not PLATFORM.fullmatch(parsed.parts[1]):
                raise ValueError("Invalid platform")

    return mapping


def connect(path):
    db = sqlite3.connect(path, timeout=30)

    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=FULL")
    db.executescript(SCHEMA)

    return db


def reconcile(db, mapping):
    now = int(time.time())
    generation = mapping["generation"]

    db.execute("BEGIN IMMEDIATE")

    try:
        library = db.execute(
            "SELECT value FROM settings WHERE key='library'"
        ).fetchone()

        if library and library[0] != mapping["library"]:
            raise ValueError("Library mismatch")

        db.execute(
            "INSERT OR REPLACE INTO settings VALUES (?,?)",
            ("library", mapping["library"])
        )

        existing = {
            row[0]: row[1:]
            for row in db.execute(
                """SELECT gc_id, path, resource_revision,
                          processed_revision, status
                   FROM jobs"""
            )
        }

        seen = set()

        for path, row in mapping["games"].items():

            parts = PurePosixPath(path).parts

            # Ports require their own editorial policy.
            if parts[0] != "roms":
                continue

            identity = row["gc_id"]
            revision = row["resource_revision"]
            platform = parts[1]

            seen.add(identity)
            old = existing.get(identity)

            if old is None:
                db.execute(
                    """INSERT INTO jobs (
                        gc_id, path, platform,
                        resource_revision, generation,
                        status, updated_at
                    ) VALUES (?,?,?,?,?,'NEW',?)""",
                    (
                        identity, path, platform,
                        revision, generation, now
                    )
                )
                continue

            old_path, old_revision, processed, status = old

            if old_path != path:
                raise ValueError("Identity/path mismatch")

            changed = old_revision != revision

            if changed:
                status = "CHANGED"
            elif status == "REMOVED":
                status = (
                    "READY" if processed == revision
                    else "INCOMPLETE"
                )

            db.execute(
                """UPDATE jobs SET
                    resource_revision=?,
                    generation=?,
                    status=?,
                    attempts=CASE WHEN ? THEN 0
                                  ELSE attempts END,
                    last_error=CASE WHEN ? THEN NULL
                                    ELSE last_error END,
                    updated_at=?
                    WHERE gc_id=?""",
                (
                    revision, generation, status,
                    changed, changed, now, identity
                )
            )

        for identity in existing.keys() - seen:
            db.execute(
                """UPDATE jobs
                   SET status='REMOVED', updated_at=?
                   WHERE gc_id=? AND status!='REMOVED'""",
                (now, identity)
            )

        db.execute(
            "INSERT OR REPLACE INTO settings VALUES (?,?)",
            ("generation", generation)
        )

        db.commit()

    except BaseException:
        db.rollback()
        raise


def report(db):
    result = Counter()

    for platform, status, count in db.execute(
        """SELECT platform, status, COUNT(*)
           FROM jobs
           GROUP BY platform, status
           ORDER BY platform, status"""
    ):
        print(
            f"PLATFORM={platform} "
            f"STATUS={status} GAMES={count}"
        )
        result[status] += count

    print("===== TOTALS =====")

    for status, count in sorted(result.items()):
        print(f"{status}={count}")

    print(f"TOTAL={sum(result.values())}")


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--mapping", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)

    args = parser.parse_args()

    mapping = load_mapping(args.mapping)

    with connect(args.database) as db:
        reconcile(db, mapping)
        report(db)

        assert db.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0] == "ok"

    print("DATABASE_INTEGRITY=PASS")


if __name__ == "__main__":
    main()
