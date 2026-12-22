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
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, aliased, mapped_column, relationship, sessionmaker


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
    # RUNNING -> AI_PENDING (photos done, waiting for the AI PC) -> DONE ; or ERROR / ABORTED
    status: Mapped[str] = mapped_column(String(20), default="RUNNING", index=True)
    result: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)  # OK / NG
    points_total: Mapped[int] = mapped_column(Integer, default=0)
    folder: Mapped[str] = mapped_column(String(512), default="")  # {P/N}_{S/N}; photos in <folder>_T and _B (_T_2 ... for repeats)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    result_dir: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)  # {P/N}/{inspection_id} in results_dir (mock: ~mock/...)
    result_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)        # copy of result.json
    inspection_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)  # {S/N}, repeat: {S/N}_2 ...
    barcode_mode: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)  # scan | test
    mock_ai: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)         # verdict is random, not real
    simulated: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)     # "AI PC, camera"; "" = all real
    grid_x: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)           # columns / rows per side
    grid_y: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # original camera photos: None = kept for good, False = deleted when newer boards come, True = deleted
    photos_deleted: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)

    images: Mapped[list["Image"]] = relationship(back_populates="run", order_by="Image.id")


class Image(Base):
    __tablename__ = "images"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"), index=True)
    side: Mapped[str] = mapped_column(String(10))  # TOP / BOTTOM
    point_index: Mapped[int] = mapped_column(Integer)
    row: Mapped[int] = mapped_column(Integer)
    col: Mapped[int] = mapped_column(Integer)
    rel_path: Mapped[str] = mapped_column(String(512), index=True)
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
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_images_rel_path ON images (rel_path)"))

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

    def free_run_code(self, base: str) -> str:
        """{P/N}_{S/N}, then ..._2, _3 when the same board is inspected again."""
        with self.session() as s:
            code, n = base, 1
            while s.scalar(select(func.count(Run.id)).where(Run.run_code == code)):
                n += 1
                code = f"{base}_{n}"
            return code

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
        """Called at start-up: runs left unfinished by a crash, power loss or closing."""
        with self.session() as s:
            runs = list(s.scalars(select(Run).where(Run.status.in_(("RUNNING", "AI_PENDING")))))
            for r in runs:
                r.status = "ABORTED"
                r.error = (r.error + " | " if r.error else "") + "app restarted during run"
                r.finished_at = datetime.now()
            return len(runs)

    # ---------------- images ----------------
    def add_images(self, rows: list[dict[str, Any]]) -> None:
        """The photos of one point, TOP and BOTTOM: all rows or none."""
        with self.session() as s:
            s.add_all([Image(**fields) for fields in rows])

    def list_images(self, run_id: int) -> list[Image]:
        with self.session() as s:
            return list(s.scalars(select(Image).where(Image.run_id == run_id).order_by(Image.id)))

    def get_image(self, image_id: int) -> Optional[Image]:
        with self.session() as s:
            return s.get(Image, image_id)

    def count_images(self, run_id: int) -> int:
        with self.session() as s:
            return s.scalar(select(func.count(Image.id)).where(Image.run_id == run_id)) or 0

    def current_images(self, run_id: int) -> list[Image]:
        """Images of a run whose file is still the one of that run.

        A stopped inspection has no result: its photos are replaced when the board is run again."""
        newer = aliased(Image)
        with self.session() as s:
            return list(s.scalars(select(Image).where(
                Image.run_id == run_id,
                ~select(newer.id).where(newer.rel_path == Image.rel_path, newer.id > Image.id).exists(),
            ).order_by(Image.id)))

    def is_unfinished_round(self, folder: str, inspection_id: str) -> bool:
        """True = the photos of this round were taken by this app and never got a result."""
        with self.session() as s:
            results = list(s.scalars(select(Run.result).where(
                Run.folder == folder, Run.inspection_id == inspection_id)))
        return bool(results) and not any(results)

    def forget_round_images(self, folder: str, inspection_id: str) -> list[str]:
        """The photo files of a round without a result were deleted: remove their rows, return the thumbnails."""
        with self.session() as s:
            rows = list(s.scalars(select(Image).join(Run, Run.id == Image.run_id).where(
                Run.folder == folder, Run.inspection_id == inspection_id, Run.result.is_(None))))
            thumbs = [i.thumb_rel_path for i in rows if i.thumb_rel_path]
            for i in rows:
                s.delete(i)
        return thumbs

    # ---------------- AI result ----------------
    def save_ai_result(self, run_id: int, result: str, result_dir: str, raw: dict[str, Any],
                       labels: dict[int, str], delete_photos: bool = False) -> None:
        """Board verdict + OK/NG per photo (labels: image id -> OK/NG) in one transaction; closes the run.
        delete_photos: the original photos may be deleted later, see next_photo_cleanup."""
        with self.session() as s:
            for img in s.scalars(select(Image).where(Image.run_id == run_id)):
                img.result = labels.get(img.id)
            run = s.get(Run, run_id)
            if run is not None:
                run.result = result
                run.result_dir = result_dir
                run.result_json = json.dumps(raw, ensure_ascii=False)
                run.status = "DONE"
                run.finished_at = datetime.now()
                run.photos_deleted = False if delete_photos else None

    def next_photo_cleanup(self, keep: int, after_id: int = 0) -> Optional[Run]:
        """The oldest finished board (id > after_id) that still has its original photos and is not among the
        newest `keep` ones."""
        with self.session() as s:
            runs = list(s.scalars(select(Run).where(Run.photos_deleted.is_(False), Run.status == "DONE")
                                  .order_by(Run.id.desc()).offset(keep)))
            return next((r for r in reversed(runs) if r.id > after_id), None)

    # ---------------- event log ----------------
    def log(self, message: str, level: str = "INFO", source: str = "APP", run_id: int | None = None) -> None:
        with self.session() as s:
            s.add(EventLog(message=message, level=level, source=source, run_id=run_id))

    def recent_events(self, limit: int = 200) -> list[EventLog]:
        with self.session() as s:
            return list(s.scalars(select(EventLog).order_by(EventLog.id.desc()).limit(limit)))
