"""SQLite storage (embedded, no server to install).

All tables are created here and nowhere else.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    event,
    func,
    inspect,
    select,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker


class Base(DeclarativeBase):
    pass


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_code: Mapped[str] = mapped_column(String(80), unique=True)
    sn: Mapped[str] = mapped_column(String(64), index=True)
    m_no: Mapped[str] = mapped_column(String(64), default="", index=True)
    p_no: Mapped[str] = mapped_column(String(64), default="")
    model: Mapped[str] = mapped_column(String(128), default="")
    pcb_length_mm: Mapped[float] = mapped_column(Float)
    pcb_width_mm: Mapped[float] = mapped_column(Float)
    fov_x_mm: Mapped[float] = mapped_column(Float)
    fov_y_mm: Mapped[float] = mapped_column(Float)
    manual: Mapped[bool] = mapped_column(Boolean, default=False)
    # RUNNING -> CAPTURED -> AI_PENDING -> DONE ; or ERROR / ABORTED
    status: Mapped[str] = mapped_column(String(20), default="RUNNING", index=True)
    result: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)  # OK / NG
    points_total: Mapped[int] = mapped_column(Integer, default=0)
    folder: Mapped[str] = mapped_column(String(512), default="")  # relative to images dir
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    images: Mapped[list["Image"]] = relationship(back_populates="run", order_by="Image.id")


class Image(Base):
    __tablename__ = "images"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"), index=True)
    side: Mapped[str] = mapped_column(String(10))  # TOP / BOTTOM
    point_index: Mapped[int] = mapped_column(Integer)
    row: Mapped[int] = mapped_column(Integer)
    col: Mapped[int] = mapped_column(Integer)
    rel_path: Mapped[str] = mapped_column(String(512))
    thumb_rel_path: Mapped[str] = mapped_column(String(512), default="")
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    captured_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    result: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)  # OK / NG
    defects_json: Mapped[str] = mapped_column(Text, default="[]")

    run: Mapped[Run] = relationship(back_populates="images")

    @property
    def defects(self) -> list[dict[str, Any]]:
        return json.loads(self.defects_json or "[]")


class AiJob(Base):
    __tablename__ = "ai_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"), unique=True)
    # PENDING -> IN_PROGRESS -> DONE ; FAILED ; CANCELLED (operator pressed Abort while waiting for AI)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    folder_path: Mapped[str] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    taken_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    worker: Mapped[str] = mapped_column(String(64), default="")
    model_version: Mapped[str] = mapped_column(String(64), default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    result_json: Mapped[str] = mapped_column(Text, default="")


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class EventLog(Base):
    __tablename__ = "event_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    level: Mapped[str] = mapped_column(String(10), default="INFO")
    source: Mapped[str] = mapped_column(String(20), default="APP")
    message: Mapped[str] = mapped_column(Text)
    run_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class Store:
    """Small data-access layer. Thread safe: one short session per call."""

    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(
            f"sqlite:///{db_path}", connect_args={"check_same_thread": False, "timeout": 10}
        )

        @event.listens_for(self.engine, "connect")
        def _pragmas(dbapi_conn, _record):  # noqa: ANN001
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        Base.metadata.create_all(self.engine)
        self._add_missing_columns()
        self._session = sessionmaker(self.engine, expire_on_commit=False)

    def _add_missing_columns(self) -> None:
        """Tiny migration: columns added to a model after the .db file was created.

        Only adds columns (never drops/renames). New columns need a server_default
        or must be nullable.
        """
        insp = inspect(self.engine)
        with self.engine.begin() as conn:
            for table in Base.metadata.sorted_tables:
                existing = {c["name"] for c in insp.get_columns(table.name)}
                for col in table.columns:
                    if col.name in existing:
                        continue
                    ddl = f'ALTER TABLE {table.name} ADD COLUMN "{col.name}" {col.type.compile(self.engine.dialect)}'
                    if col.server_default is not None:
                        ddl += f" DEFAULT '{col.server_default.arg}'"
                    conn.execute(text(ddl))

    @contextmanager
    def session(self) -> Iterator[Session]:
        with self._session() as s:
            try:
                yield s
                s.commit()
            except Exception:
                s.rollback()
                raise

    # ---------------- settings ----------------
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self.session() as s:
            row = s.get(Setting, key)
            return row.value if row else default

    def set_setting(self, key: str, value: Any) -> None:
        with self.session() as s:
            s.merge(Setting(key=key, value=str(value)))

    def get_float(self, key: str, default: float) -> float:
        try:
            return float(self.get_setting(key, str(default)))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return default

    # ---------------- runs ----------------
    def create_run(self, **fields: Any) -> Run:
        with self.session() as s:
            run = Run(**fields)
            s.add(run)
            s.flush()
            return run

    def update_run(self, run_id: int, **fields: Any) -> None:
        with self.session() as s:
            run = s.get(Run, run_id)
            if run is None:
                return
            for k, v in fields.items():
                setattr(run, k, v)

    def run_code_exists(self, run_code: str) -> bool:
        with self.session() as s:
            return s.scalar(select(func.count(Run.id)).where(Run.run_code == run_code)) > 0

    def get_run(self, run_id: int) -> Optional[Run]:
        with self.session() as s:
            return s.get(Run, run_id)

    def list_runs(self, limit: int = 200, search: str = "") -> list[Run]:
        with self.session() as s:
            q = select(Run).order_by(Run.id.desc()).limit(limit)
            if search:
                like = f"%{search}%"
                q = q.where((Run.sn.like(like)) | (Run.m_no.like(like)) | (Run.run_code.like(like)))
            return list(s.scalars(q))

    def mark_unfinished_runs_aborted(self) -> int:
        """Called at start-up: runs left RUNNING by a crash/power loss."""
        with self.session() as s:
            runs = list(s.scalars(select(Run).where(Run.status == "RUNNING")))
            for r in runs:
                r.status = "ABORTED"
                r.error = (r.error + " | " if r.error else "") + "app restarted during run"
                r.finished_at = datetime.now()
            return len(runs)

    # ---------------- images ----------------
    def add_image(self, **fields: Any) -> Image:
        with self.session() as s:
            img = Image(**fields)
            s.add(img)
            s.flush()
            return img

    def list_images(self, run_id: int) -> list[Image]:
        with self.session() as s:
            return list(s.scalars(select(Image).where(Image.run_id == run_id).order_by(Image.id)))

    def get_image(self, image_id: int) -> Optional[Image]:
        with self.session() as s:
            return s.get(Image, image_id)

    def count_images(self, run_id: int) -> int:
        with self.session() as s:
            return s.scalar(select(func.count(Image.id)).where(Image.run_id == run_id)) or 0

    # ---------------- AI jobs ----------------
    def create_ai_job(self, run_id: int, folder_path: str) -> AiJob:
        with self.session() as s:
            job = AiJob(run_id=run_id, folder_path=folder_path)
            s.add(job)
            s.flush()
            return job

    def take_next_ai_job(self, worker: str, job_timeout_sec: float) -> Optional[AiJob]:
        """Atomically hand the oldest pending job to an AI worker."""
        with self.session() as s:
            # Requeue jobs whose worker went silent.
            now = datetime.now()
            for job in s.scalars(select(AiJob).where(AiJob.status == "IN_PROGRESS")):
                if job.taken_at and (now - job.taken_at).total_seconds() > job_timeout_sec:
                    job.status = "PENDING"
            s.flush()
            job = s.scalars(
                select(AiJob).where(AiJob.status == "PENDING").order_by(AiJob.id).limit(1)
            ).first()
            if job is None:
                return None
            job.status = "IN_PROGRESS"
            job.taken_at = now
            job.worker = worker
            job.attempts += 1
            return job

    def get_ai_job(self, job_id: int) -> Optional[AiJob]:
        with self.session() as s:
            return s.get(AiJob, job_id)

    def get_ai_job_for_run(self, run_id: int) -> Optional[AiJob]:
        with self.session() as s:
            return s.scalars(select(AiJob).where(AiJob.run_id == run_id)).first()

    def finish_ai_job(self, job_id: int, result: str, model_version: str, raw: dict[str, Any],
                      patch_defects: dict[tuple[str, str], list]) -> Optional[Run]:
        """Store the board verdict from result.json and close the run.

        patch_defects: {("F"|"B", "250052892_r2c3.png"): [defect, ...]} -> those patches are NG,
        the other patches OK.
        """
        with self.session() as s:
            job = s.get(AiJob, job_id)
            if job is None:
                return None
            job.status = "DONE"
            job.finished_at = datetime.now()
            job.model_version = model_version
            job.result_json = json.dumps(raw, ensure_ascii=False)

            for img in s.scalars(select(Image).where(Image.run_id == job.run_id)):
                parts = img.rel_path.split("/")
                defects = patch_defects.get((parts[-2].rsplit("_", 1)[-1], parts[-1]), [])
                img.result = "NG" if defects else "OK"
                img.defects_json = json.dumps(defects, ensure_ascii=False)

            run = s.get(Run, job.run_id)
            if run is not None:
                run.result = result
                run.status = "DONE"
                run.finished_at = datetime.now()
            return run

    def cancel_waiting_ai_jobs(self) -> list[int]:
        """Abort while a board waits for the AI: cancel its job (PENDING / IN_PROGRESS), run -> ABORTED.

        Returns the run ids. A worker that still answers later gets 409 (api.py)."""
        with self.session() as s:
            run_ids = []
            now = datetime.now()
            for job in s.scalars(select(AiJob).where(AiJob.status.in_(("PENDING", "IN_PROGRESS")))):
                job.status = "CANCELLED"
                job.finished_at = now
                run = s.get(Run, job.run_id)
                if run is not None and run.status == "AI_PENDING":
                    run.status = "ABORTED"
                    run.error = "AI check aborted by operator"
                    run.finished_at = now
                run_ids.append(job.run_id)
            return run_ids

    def fail_ai_job(self, job_id: int, message: str) -> None:
        with self.session() as s:
            job = s.get(AiJob, job_id)
            if job is None or job.status == "CANCELLED":
                return
            job.status = "FAILED"
            job.finished_at = datetime.now()
            job.result_json = json.dumps({"error": message}, ensure_ascii=False)
            run = s.get(Run, job.run_id)
            if run is not None:
                run.status = "ERROR"
                run.error = f"AI: {message}"
                run.finished_at = datetime.now()

    def ai_queue_counts(self) -> dict[str, int]:
        with self.session() as s:
            rows = s.execute(select(AiJob.status, func.count(AiJob.id)).group_by(AiJob.status)).all()
            return {status: n for status, n in rows}

    # ---------------- event log ----------------
    def log(self, message: str, level: str = "INFO", source: str = "APP", run_id: int | None = None) -> None:
        with self.session() as s:
            s.add(EventLog(message=message, level=level, source=source, run_id=run_id))

    def recent_events(self, limit: int = 200) -> list[EventLog]:
        with self.session() as s:
            return list(s.scalars(select(EventLog).order_by(EventLog.id.desc()).limit(limit)))
