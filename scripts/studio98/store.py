"""Private, transactional Studio job and event persistence."""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import sqlite3
import time

ID = re.compile(r"[a-f0-9]{64}\Z")
RUNNING = {"analyzing", "synthesizing", "verifying", "recovering", "assembling"}
TERMINAL = {"cancelled", "failed", "needs_review", "completed_verified", "remote_ready", "preview_ready"}
STEPS = {"analyzing": ("analyze", "Analyzing chapters"), "synthesizing": ("synthesize", "Generating narration"),
         "verifying": ("verify", "Checking source and audio"), "recovering": ("verify", "Checking recovery candidates"),
         "assembling": ("deliver", "Assembling and validating M4B"), "remote_ready": ("deliver", "Ready for verified transfer")}


class StudioError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Cancelled(Exception):
    pass


class Store:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.database = self.root / "jobs.sqlite3"
        with self.db() as db:
            db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS jobs(
              id TEXT PRIMARY KEY, created REAL NOT NULL, updated REAL NOT NULL,
              status TEXT NOT NULL, cancel INTEGER NOT NULL DEFAULT 0, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(
              id INTEGER PRIMARY KEY AUTOINCREMENT, job TEXT NOT NULL, data TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS job_events ON events(job,id);
            """)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def directory(self, ident):
        if not isinstance(ident, str) or not ID.fullmatch(ident):
            raise StudioError("not_found", "Unknown job")
        return self.root / ident

    def unpack(self, row):
        return {**json.loads(row["data"]), "jobId": row["id"], "status": row["status"],
                "createdAt": row["created"], "updatedAt": row["updated"], "cancelRequested": bool(row["cancel"])}

    def query(self, db, ident):
        self.directory(ident)
        row = db.execute("SELECT * FROM jobs WHERE id=?", (ident,)).fetchone()
        if row is None:
            raise StudioError("not_found", "Unknown job")
        return row

    def get(self, ident):
        with self.db() as db:
            return self.unpack(self.query(db, ident))

    def insert(self, ident, data, status="queued"):
        now = time.time()
        with self.db() as db:
            new = db.execute("INSERT OR IGNORE INTO jobs(id,created,updated,status,data) VALUES(?,?,?,?,?)",
                             (ident, now, now, status, json.dumps(data))).rowcount
            if new:
                self.event(db, ident, {"type": "log", "line": "Accepted source."})
            return self.unpack(self.query(db, ident))

    def event(self, db, ident, body):
        db.execute("INSERT INTO events(job,data) VALUES(?,?)", (ident, json.dumps(body)))

    def update(self, ident, status=None, event=None, **data):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.query(db, ident)
            original = json.loads(row["data"])
            db.execute("UPDATE jobs SET status=?, updated=?, data=? WHERE id=?",
                       (status or row["status"], time.time(), json.dumps({**original, **data}), ident))
            if event:
                self.event(db, ident, event)
            return self.unpack(self.query(db, ident))

    def events(self, ident, after):
        with self.db() as db:
            self.query(db, ident)
            rows = db.execute("SELECT id,data FROM events WHERE job=? AND id>? ORDER BY id LIMIT 200",
                              (ident, after))
            return [{"id": row["id"], **json.loads(row["data"])} for row in rows]

    def list(self):
        with self.db() as db:
            return [self.unpack(row) for row in db.execute("SELECT * FROM jobs ORDER BY created DESC LIMIT 200")]

    def claim(self):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
            if row:
                db.execute("UPDATE jobs SET status='analyzing',updated=? WHERE id=?", (time.time(), row["id"]))
                return self.unpack(self.query(db, row["id"]))
        return None

    def recover(self):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT id,status,cancel FROM jobs").fetchall():
                if row["status"] in RUNNING:
                    db.execute("UPDATE jobs SET status=?,updated=? WHERE id=?",
                               ("cancelled" if row["cancel"] else "queued", time.time(), row["id"]))
                    self.event(db, row["id"], {"type": "log", "line": "Recovered an interrupted worker."})

    def cancel(self, ident):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.query(db, ident)
            if row["status"] not in (RUNNING | {"queued"}):
                return self.unpack(row)
            target = "cancelled" if row["status"] == "queued" else row["status"]
            db.execute("UPDATE jobs SET status=?,cancel=1,updated=? WHERE id=?", (target, time.time(), ident))
            return self.unpack(self.query(db, ident))

    def resume(self, ident):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.query(db, ident)
            if row["status"] in {"cancelled", "failed", "preview_ready", "needs_review"}:
                data = json.loads(row["data"])
                data.update(previewOnly=False, error=None)
                db.execute("UPDATE jobs SET status='queued',cancel=0,updated=?,data=? WHERE id=?",
                           (time.time(), json.dumps(data), ident))
                self.event(db, ident, {"type": "log", "line": "Resuming from stored checkpoints."})
            return self.unpack(self.query(db, ident))

    def accept_review(self, ident, checksum):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.query(db, ident)
            data = json.loads(row["data"])
            previous = data.get("reviewAcceptance")
            if previous and previous["evidenceSha256"] == checksum and row["status"] != "needs_review":
                return self.unpack(row)
            verification = data.get("verification", {})
            if (row["status"] != "needs_review" or (data.get("error") or {}).get("code") != "content_review"
                    or verification.get("reviewEvidenceSha256") != checksum
                    or not verification.get("unresolved")
                    or any(verification.get(key) is not True for key in
                           ("sourceComplete", "chapterStructureChecked", "waveformsChecked"))):
                raise StudioError("conflict", "This evidence is stale or the job cannot be approved.")
            data.update(reviewAcceptance={"evidenceSha256": checksum, "acceptedAt": time.time()},
                        error=None, previewOnly=False)
            db.execute("UPDATE jobs SET status='queued',cancel=0,updated=?,data=? WHERE id=?",
                       (time.time(), json.dumps(data), ident))
            self.event(db, ident, {"type": "log", "line": "User approved delivery with flagged audio."})
            return self.unpack(self.query(db, ident))

    def check_cancel(self, ident):
        if self.get(ident)["cancelRequested"]:
            raise Cancelled

    def progress(self, ident, stage, **metrics):
        key, default_label = STEPS[stage]
        stage_label = metrics.pop("stageLabel", None) or default_label
        record = {"type": "progress", "stageKey": key, "stageLabel": stage_label,
                  "connectionStatus": "Voxtral MLX", **metrics}
        self.update(ident, stage, record, progress=record)
