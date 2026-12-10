"""Append-only run reports and content-addressed WAV seeds in one local SQLite database."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from ..__main__ import compact


class RunStore:
    def __init__(self, directory):
        self.path = Path(directory) / "experiments.sqlite3"

    def connect(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=30)
        db.executescript("""
            CREATE TABLE IF NOT EXISTS recordings (
                id TEXT PRIMARY KEY, metadata TEXT NOT NULL, wav BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS batches (
                id TEXT PRIMARY KEY, request_hash TEXT NOT NULL, result TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, summary TEXT NOT NULL, report TEXT NOT NULL
            );
        """)
        return db

    def add_recording(self, metadata, wav):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO recordings VALUES (?, ?, ?)",
                       (metadata["id"], compact(metadata), wav))

    def recordings(self):
        with closing(self.connect()) as db:
            return [json.loads(row[0]) for row in db.execute(
                "SELECT metadata FROM recordings ORDER BY rowid DESC")]

    def wav(self, key):
        with closing(self.connect()) as db:
            row = db.execute("SELECT wav FROM recordings WHERE id = ?", (key,)).fetchone()
        if row is None:
            raise ValueError("找不到选定的 WAV，请重新选择录音种子")
        return row[0]

    def recent(self):
        with closing(self.connect()) as db:
            return [json.loads(row[0]) for row in db.execute(
                "SELECT summary FROM runs ORDER BY rowid DESC LIMIT 50")]

    def get(self, run_id):
        with closing(self.connect()) as db:
            row = db.execute("SELECT report FROM runs WHERE id = ?", (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_batch(self, batch_id, request_hash, produce):
        # All local simulation arms are bounded. One transaction also serializes retries
        # from two tabs/processes; a crash rolls back the entire batch.
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT request_hash, result FROM batches WHERE id = ?", (batch_id,)).fetchone()
            if row:
                if row[0] != request_hash:
                    raise ValueError("同一 request_id 已用于另一组实验参数")
                return json.loads(row[1])
            result = {"batch_id": batch_id, "runs": []}
            for report in produce():
                summary = summarize(report)
                db.execute("INSERT INTO runs VALUES (?, ?, ?)",
                           (report["run_id"], compact(summary), compact(report)))
                result["runs"].append(summary)
            db.execute("INSERT INTO batches VALUES (?, ?, ?)", (batch_id, request_hash, compact(result)))
        return result


def summarize(report):
    config = report["config"]
    selected = {k: config["user"][k] for k in ("seed", "seat", "recording_id") if k in config["user"]}
    return {"run_id": report["run_id"], "batch_id": report["batch_id"], "created_at": report["created_at"],
            "scenario": config["scenario"]["title"], "assistant": config["assistant"]["id"],
            "user_mode": config["user"]["mode"], "input": selected, "comparison": report["comparison"],
            "execution": report["execution"]["status"], "task": report["task"]["status"],
            "commits": len(report["commits"]) if report["initial_state"] is not None else None}
