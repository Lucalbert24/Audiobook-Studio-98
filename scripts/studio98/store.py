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


def valid_artifact(artifact):
    """Single authoritative artifact receipt validity predicate."""
    if not isinstance(artifact, dict):
        return False
    name = artifact.get("filename")
    checksum = artifact.get("sha256")
    size = artifact.get("size")
    return (
        isinstance(name, str)
        and bool(name.strip())
        and name not in {".", ".."}
        and "/" not in name
        and "\\" not in name
        and isinstance(checksum, str)
        and bool(re.fullmatch(r"[a-f0-9]{64}", checksum))
        and type(size) is int
        and size > 0
    )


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
            CREATE INDEX IF NOT EXISTS jobs_status_created ON jobs(status,created DESC);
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

    def insert(self, ident, data, status="queued", *, admit=None):
        now = time.time()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if admit is not None:
                admit()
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

    def has_status(self, statuses):
        """Indexed existence check independent of history pagination."""
        targets = tuple(sorted(set(statuses)))
        if not targets:
            return False
        placeholders = ",".join("?" for _ in targets)
        with self.db() as db:
            row = db.execute(f"SELECT 1 FROM jobs WHERE status IN ({placeholders}) LIMIT 1", targets).fetchone()
            return row is not None

    def has_incomplete_ready(self):
        """Return True if any remote_ready row lacks a valid artifact receipt."""
        with self.db() as db:
            rows = db.execute("SELECT data FROM jobs WHERE status='remote_ready'").fetchall()
            for row in rows:
                data = json.loads(row["data"])
                if not valid_artifact(data.get("artifact")):
                    return True
            return False

    def list_by_status(self, statuses, limit=200, offset=0, prioritize_ready=False):
        """Indexed operational query for active or pending-delivery jobs."""
        targets = tuple(sorted(set(statuses)))
        if not targets:
            return []
        placeholders = ",".join("?" for _ in targets)
        order = (
            "CASE WHEN status='remote_ready' THEN 0 ELSE 1 END, updated DESC, id ASC"
            if prioritize_ready
            else "updated DESC, id ASC"
        )
        with self.db() as db:
            rows = db.execute(
                f"SELECT * FROM jobs WHERE status IN ({placeholders}) ORDER BY {order} LIMIT ? OFFSET ?",
                (*targets, int(limit), max(0, int(offset))),
            )
            return [self.unpack(row) for row in rows]

    def claim(self):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM jobs WHERE status='queued' "
                "AND COALESCE(json_extract(data, '$.pendingReset'), 0) = 0 "
                "ORDER BY created LIMIT 1"
            ).fetchone()
            if row:
                db.execute("UPDATE jobs SET status='analyzing',updated=? WHERE id=?", (time.time(), row["id"]))
                return self.unpack(self.query(db, row["id"]))
        return None

    def list_pending_resets(self):
        with self.db() as db:
            rows = db.execute(
                "SELECT id FROM jobs WHERE COALESCE(json_extract(data, '$.pendingReset'), 0) != 0 ORDER BY updated ASC"
            ).fetchall()
            return [row["id"] for row in rows]

    def clear_review_acceptance(self, ident):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.query(db, ident)
            data = json.loads(row["data"])
            if data.pop("reviewAcceptance", None) is not None:
                db.execute("UPDATE jobs SET updated=?, data=? WHERE id=?", (time.time(), json.dumps(data), ident))
            return self.unpack(self.query(db, ident))

    def publish_ready(self, ident, *, verification, artifact, remote_completed_at, **metrics):
        """Atomically commit progress, verification, artifact, event, and remote_ready status."""
        if not valid_artifact(artifact):
            raise StudioError("invalid_argument", "Cannot publish remote_ready without a valid artifact receipt.")
        key, default_label = STEPS["remote_ready"]
        stage_label = metrics.pop("stageLabel", None) or default_label
        record = {
            "type": "progress",
            "stageKey": key,
            "stageLabel": stage_label,
            "connectionStatus": "Voxtral MLX",
            "progress": 96,
            "verificationProgress": 1,
            **metrics,
        }
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.query(db, ident)
            if row["cancel"]:
                raise Cancelled
            original = json.loads(row["data"])
            payload = {
                **original,
                "progress": record,
                "verification": verification,
                "artifact": artifact,
                "remoteCompletedAt": remote_completed_at,
            }
            db.execute(
                "UPDATE jobs SET status='remote_ready', updated=?, data=? WHERE id=?",
                (time.time(), json.dumps(payload), ident),
            )
            self.event(db, ident, record)
            return self.unpack(self.query(db, ident))

    def recover(self):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT id,status,cancel,data FROM jobs").fetchall():
                if row["status"] in RUNNING:
                    db.execute("UPDATE jobs SET status=?,updated=? WHERE id=?",
                               ("cancelled" if row["cancel"] else "queued", time.time(), row["id"]))
                    self.event(db, row["id"], {"type": "log", "line": "Recovered an interrupted worker."})
                elif row["status"] == "remote_ready":
                    data = json.loads(row["data"])
                    if not valid_artifact(data.get("artifact")):
                        target = "cancelled" if row["cancel"] else "queued"
                        db.execute("UPDATE jobs SET status=?,updated=? WHERE id=?",
                                   (target, time.time(), row["id"]))
                        self.event(db, row["id"], {
                            "type": "log",
                            "line": "Recovered incomplete remote_ready row lacking artifact receipt.",
                        })

    def acknowledge(self, ident, checksum, completed_at):
        """Atomically commit verified delivery ACK with compare-and-set idempotence."""
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.query(db, ident)
            data = json.loads(row["data"])
            artifact = data.get("artifact")
            if (
                row["status"] not in {"remote_ready", "completed_verified"}
                or not valid_artifact(artifact)
                or not isinstance(checksum, str)
                or checksum != artifact["sha256"]
            ):
                raise StudioError("checksum_conflict", "The delivery receipt must match the verified remote audiobook.")
            if row["status"] == "completed_verified":
                prior_sha = data.get("deliveredSha256")
                if prior_sha and prior_sha != checksum:
                    raise StudioError("checksum_conflict", "The delivery receipt differs from the committed delivery hash.")
                return self.unpack(row)
            data["completedAt"] = completed_at
            data["deliveredSha256"] = checksum
            db.execute(
                "UPDATE jobs SET status='completed_verified', updated=?, data=? WHERE id=?",
                (time.time(), json.dumps(data), ident),
            )
            return self.unpack(self.query(db, ident))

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

    def change_narrator(self, ident, narrator_id, *, start=False):
        """Atomically update narrator on a mutable job and clear stale review/verification state."""
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.query(db, ident)
            if row["status"] in RUNNING:
                raise StudioError("conflict", "Wait for the active job step to finish before changing narrator.")
            if row["status"] in {"remote_ready", "completed_verified"}:
                raise StudioError("conflict", "Cannot replace narrator evidence on an already verified audiobook.")
            data = json.loads(row["data"])
            changed = data.get("narrator") != narrator_id
            if not changed and not start:
                return self.unpack(row)
            if changed:
                data["narrator"] = narrator_id
                data["pendingReset"] = True
                for stale_key in ("verification", "reviewAcceptance", "preview", "error", "progress"):
                    data.pop(stale_key, None)
            next_status = row["status"]
            next_cancel = row["cancel"]
            if start:
                data["previewOnly"] = False
                data.pop("error", None)
                next_status = "queued"
                next_cancel = 0
            elif changed and row["status"] == "needs_review":
                next_status = "uploaded"
                next_cancel = 0
            db.execute(
                "UPDATE jobs SET status=?, cancel=?, updated=?, data=? WHERE id=?",
                (next_status, next_cancel, time.time(), json.dumps(data), ident),
            )
            return self.unpack(self.query(db, ident))

    def clear_pending_reset(self, ident):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.query(db, ident)
            data = json.loads(row["data"])
            if data.pop("pendingReset", None) is not None:
                db.execute("UPDATE jobs SET updated=?, data=? WHERE id=?", (time.time(), json.dumps(data), ident))
            return self.unpack(self.query(db, ident))

    def accept_review(self, ident, checksum, *, verified_evidence=None):
        current = self.get(ident)
        previous = current.get("reviewAcceptance")
        if previous and previous["evidenceSha256"] == checksum and current["status"] != "needs_review":
            return current
        from studio98.pipeline import VerifiedReviewEvidence, validate_review_evidence
        if verified_evidence is None:
            verified_evidence = validate_review_evidence(self.directory(ident), current, expected_sha=checksum)
        elif not (
            isinstance(verified_evidence, VerifiedReviewEvidence)
            and verified_evidence.job_id == ident
            and verified_evidence.evidence_sha256 == checksum
        ):
            raise StudioError("conflict", "Review acceptance requires genuinely verified disk evidence.")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.query(db, ident)
            data = json.loads(row["data"])
            previous = data.get("reviewAcceptance")
            if previous and previous["evidenceSha256"] == checksum and row["status"] != "needs_review":
                return self.unpack(row)
            verification = data.get("verification", {})
            if (row["status"] != "needs_review" or data.get("pendingReset")
                    or (data.get("error") or {}).get("code") != "content_review"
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
