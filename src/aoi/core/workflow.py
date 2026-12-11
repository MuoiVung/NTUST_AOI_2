"""The inspection pipeline as ONE state machine, running in ONE worker thread.

All PLC traffic happens in this thread, except the heartbeat (own thread, see
_heartbeat_loop); the SLMP bus serialises requests with a lock. At each point the
cameras shoot in parallel (one helper thread per camera); this thread waits for
all of them, writes the DB and only then raises capture done.
The UI never calls the PLC: it sends commands (start/abort/reset) through a
queue and reads `snapshot()` - a copy of the state - on a timer.

Pipeline (see docs/pipeline.png):
  1-2  operator places PCB, S/N is entered/scanned
  3    shopfloor lookup (or manual mode: S/N + size typed by the operator)
  4    create image folder
  5    send PCB size + FOV + S/N to PLC, raise START
  6    PLC computes capture points
  7-11 loop: PLC capture request -> both cameras -> save + DB -> capture done
  12   PLC home, ALL_DONE
  13   check image count
  14   create AI job (AI PC picks it up through the job API)
  15-16 result arrives -> shown in UI
"""

from __future__ import annotations

import queue
from concurrent.futures import ThreadPoolExecutor
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Optional

from ..config import AppConfig
from ..db import Store
from ..devices.camera import Camera
from ..devices.plc import (
    STATUS_ALL_DONE,
    STATUS_CAPTURE_REQUEST,
    PlcError,
    PlcLink,
)
from ..integrations.shopfloor import ProductInfo, Shopfloor, ShopfloorError
from ..storage import ImageStore


class State(str, Enum):
    CONNECTING = "CONNECTING"
    IDLE = "IDLE"
    LOOKUP = "LOOKUP"
    SENDING = "SENDING"
    WAIT_PLC = "WAIT_PLC"
    CAPTURING = "CAPTURING"
    FINISHING = "FINISHING"
    ERROR = "ERROR"
    STOPPED = "STOPPED"


STATE_TEXT = {
    State.CONNECTING: "Connecting to PLC / cameras",
    State.IDLE: "Ready - enter S/N",
    State.LOOKUP: "Looking up product",
    State.SENDING: "Sending job to PLC",
    State.WAIT_PLC: "Waiting for PLC",
    State.CAPTURING: "Capturing",
    State.FINISHING: "Checking images",
    State.ERROR: "Error - press Reset",
    State.STOPPED: "Stopped",
}

SETTING_FOV_X = "fov_x_mm"
SETTING_FOV_Y = "fov_y_mm"


@dataclass
class StartRequest:
    sn: str
    manual_length_mm: Optional[float] = None
    manual_width_mm: Optional[float] = None
    manual_pn: str = ""  # P/N typed in manual mode (used in the folder name)


@dataclass
class Snapshot:
    state: State
    state_text: str
    message: str
    plc_connected: bool
    cameras_ready: bool
    run_id: Optional[int]
    last_run_id: Optional[int]
    points_done: int
    points_total: int
    current_point: Optional[tuple[int, int]]
    error: str
    events: list[str] = field(default_factory=list)


class Workflow:
    def __init__(
        self,
        cfg: AppConfig,
        store: Store,
        plc: PlcLink,
        cameras: list[Camera],
        shopfloor: Shopfloor,
        images: ImageStore,
        clock: Callable[[], float] = time.time,
    ):
        self.cfg = cfg
        self.store = store
        self.plc = plc
        self.cameras = cameras
        self.shopfloor = shopfloor
        self.images = images
        self.clock = clock

        self._commands: "queue.Queue[tuple[str, Any]]" = queue.Queue()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

        self.state = State.CONNECTING
        self.message = ""
        self.error = ""
        self.run_id: Optional[int] = None
        self.last_run_id: Optional[int] = None
        self.run_sn = ""
        self.run_folder = ""
        self.run_base = ""  # {P/N}_{S/N}
        self.points_total = 0
        self.points_done = 0
        self.current_point: Optional[tuple[int, int]] = None
        self.last_point_index: Optional[int] = None
        self.capture_done_raised = False
        self.wait_since = 0.0
        self.next_connect_at = 0.0
        self.connect_attempts = 0
        self.last_heartbeat = 0.0
        self._hb_thread: Optional[threading.Thread] = None
        # Cameras shoot in parallel (each camera is a separate device); started only by this workflow.
        self._shooter = ThreadPoolExecutor(max_workers=max(1, len(cameras)), thread_name_prefix="camera")
        self._hb_error: Optional[Exception] = None  # set by the heartbeat thread, raised by the worker
        self.plc_link_status: Optional[int] = None  # D1800 as last read: 1 OK, 2 timeout (UI only)
        self.events: deque[str] = deque(maxlen=200)

    # ------------------------------------------------------------------ API
    def start(self) -> None:
        aborted = self.store.mark_unfinished_runs_aborted()
        if aborted:
            self._event(f"{aborted} unfinished run(s) from last session marked ABORTED", "WARN")
        self._thread = threading.Thread(target=self._loop, name="workflow", daemon=True)
        self._thread.start()
        self._hb_thread = threading.Thread(target=self._heartbeat_loop, name="plc-heartbeat", daemon=True)
        self._hb_thread.start()

    def shutdown(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        if self._hb_thread:
            self._hb_thread.join(timeout=2)
        self._shooter.shutdown(wait=True, cancel_futures=True)
        self.plc.close()
        for cam in self.cameras:
            try:
                cam.close()
            except Exception:
                pass

    def request_start(self, req: StartRequest) -> None:
        self._commands.put(("start", req))

    def request_abort(self) -> None:
        self._commands.put(("abort", None))

    def request_reset(self) -> None:
        self._commands.put(("reset", None))

    def snapshot(self) -> Snapshot:
        with self._lock:
            return Snapshot(
                state=self.state,
                state_text=STATE_TEXT[self.state],
                message=self.message,
                plc_connected=self.plc.connected,
                cameras_ready=all(self._cam_ready(c) for c in self.cameras),
                run_id=self.run_id,
                last_run_id=self.last_run_id,
                points_done=self.points_done,
                points_total=self.points_total,
                current_point=self.current_point,
                error=self.error,
                events=list(self.events)[-50:],
            )

    @property
    def fov(self) -> tuple[float, float]:
        return (
            self.store.get_float(SETTING_FOV_X, self.cfg.default_fov_x_mm),
            self.store.get_float(SETTING_FOV_Y, self.cfg.default_fov_y_mm),
        )

    # ------------------------------------------------------------ internals
    @staticmethod
    def _cam_ready(cam: Camera) -> bool:
        try:
            return cam.ready()
        except Exception:
            return False

    def _event(self, text: str, level: str = "INFO") -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        with self._lock:
            self.events.append(f"{stamp} [{level}] {text}")
        try:
            self.store.log(text, level=level, source="WORKFLOW", run_id=self.run_id)
        except Exception:
            pass

    def _set(self, state: State, message: str = "") -> None:
        with self._lock:
            changed = state != self.state
            self.state = state
            self.message = message
        if changed:
            self._event(f"-> {state.value}" + (f": {message}" if message else ""))

    def _fail(self, message: str, connection_lost: bool = False) -> None:
        """Stop the current run. Connection problems retry automatically;
        everything else waits for the operator to press Reset."""
        self._event(message, "ERROR")
        if self.run_id is not None:
            self.store.update_run(self.run_id, status="ERROR", error=message, finished_at=datetime.now())
            self._end_run()
        try:
            if self.plc.connected:
                self.plc.clear_start()
                self.plc.set_capture_done(False)
        except Exception:
            pass
        if connection_lost:
            self.plc.close()
            with self._lock:
                self.error = message
            self._schedule_reconnect()
            self._set(State.CONNECTING, message)
        else:
            with self._lock:
                self.error = message
            self._set(State.ERROR, message)

    def _end_run(self) -> None:
        with self._lock:
            self.last_run_id = self.run_id
            self.run_id = None
            self.current_point = None

    def _schedule_reconnect(self) -> None:
        self.connect_attempts += 1
        delay = min(2.0 * (2 ** (self.connect_attempts - 1)), 30.0)
        self.next_connect_at = self.clock() + delay

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._handle_commands()
                self._tick()
                err, self._hb_error = self._hb_error, None
                if err is not None and self.plc.connected:
                    raise PlcError(f"heartbeat failed: {err}")
            except PlcError as exc:
                self._fail(f"PLC communication lost: {exc}", connection_lost=True)
            except Exception as exc:  # never let the worker thread die
                self._fail(f"Unexpected error: {exc!r}")
            time.sleep(0.02)

    def _heartbeat_loop(self) -> None:
        """Clear the PLC's heartbeat bit (M1500) every heartbeat_interval_sec, ALL the time.

        Own thread, because the workflow thread can be busy for seconds (2 cameras ~3 s per point,
        opening cameras, START pulse) and the PLC flags a link timeout after 3 s. The SLMP bus
        serialises requests with a lock, so this thread and the workflow thread share one socket.
        An error is handed to the workflow thread, which marks the link lost and reconnects.
        """
        interval = self.cfg.plc.heartbeat_interval_sec
        while not self._stop.wait(interval):
            if not self.plc.connected:
                continue
            try:
                self.plc_link_status = self.plc.heartbeat()
                self.last_heartbeat = self.clock()
            except Exception as exc:
                self._hb_error = exc

    def _handle_commands(self) -> None:
        while True:
            try:
                cmd, arg = self._commands.get_nowait()
            except queue.Empty:
                return
            if cmd == "start":
                if self.state != State.IDLE:
                    self._event(f"Start ignored: machine is {self.state.value}", "WARN")
                    continue
                self._begin_run(arg)
            elif cmd == "abort":
                if self.run_id is None:
                    # capture already finished: Abort stops the wait for the AI result instead
                    runs = self.store.cancel_waiting_ai_jobs()
                    if runs:
                        self._event(f"AI check aborted by operator (run {', '.join(map(str, runs))})", "WARN")
                    continue
                if self.run_id is not None:
                    self._event("Run aborted by operator", "WARN")
                    self.store.update_run(self.run_id, status="ABORTED", finished_at=datetime.now())
                    self._end_run()
                    if self.plc.connected:
                        self.plc.clear_start()
                        self.plc.set_capture_done(False)
                    self._set(State.IDLE)
            elif cmd == "reset":
                if self.state == State.ERROR:
                    with self._lock:
                        self.error = ""
                    self._set(State.IDLE if self.plc.connected else State.CONNECTING)

    # ---------------------------------------------------------------- states
    def _tick(self) -> None:
        if self.state == State.CONNECTING:
            self._tick_connecting()
        elif self.state == State.WAIT_PLC:
            self._tick_wait_plc()
        elif self.state == State.CAPTURING:
            self._tick_capturing()

    def _tick_connecting(self) -> None:
        if self.clock() < self.next_connect_at:
            return
        try:
            for cam in self.cameras:
                if not self._cam_ready(cam):
                    cam.open()
            self.plc.connect()
            self.plc.clear_start()
            self.plc.set_capture_done(False)
        except Exception as exc:
            self.plc.close()
            self._schedule_reconnect()
            with self._lock:
                self.message = f"Connect failed ({exc}); retry #{self.connect_attempts}"
            return
        self.connect_attempts = 0
        with self._lock:
            self.error = ""
        self._event(f"PLC connected ({self.cfg.plc.host}:{self.cfg.plc.port})" if not self.cfg.sim
                    else "Simulated PLC connected")
        self._set(State.IDLE)

    def _begin_run(self, req: StartRequest) -> None:
        sn = req.sn.strip()
        if not sn:
            self._event("Empty S/N", "WARN")
            return
        # step 3: product info
        manual = req.manual_length_mm is not None and req.manual_width_mm is not None
        self._set(State.LOOKUP, sn)
        if manual:
            info = ProductInfo(sn=sn, m_no="MANUAL", p_no=req.manual_pn.strip() or "MANUAL", model="",
                               length_mm=float(req.manual_length_mm), width_mm=float(req.manual_width_mm))
        else:
            try:
                info = self.shopfloor.lookup(sn)
            except ShopfloorError as exc:
                self._fail(f"Shopfloor: {exc}")
                return
        if not (0 < info.length_mm <= 1000 and 0 < info.width_mm <= 1000):
            self._fail(f"Invalid PCB size {info.length_mm} x {info.width_mm} mm")
            return

        # step 4: run record + folder
        fov_x, fov_y = self.fov
        folder = self.images.run_folder(info.p_no, info.sn, self.store.run_code_exists)
        run_code = folder  # unique: one folder per inspection
        (self.images.images_dir / folder).mkdir(parents=True, exist_ok=True)
        run = self.store.create_run(
            run_code=run_code, sn=info.sn, m_no=info.m_no, p_no=info.p_no, model=info.model,
            pcb_length_mm=info.length_mm, pcb_width_mm=info.width_mm,
            fov_x_mm=fov_x, fov_y_mm=fov_y, manual=manual, folder=folder,
        )
        with self._lock:
            self.run_id = run.id
            self.run_sn = info.sn
            self.run_folder = folder
            self.run_base = self.images.board_base(info.p_no, info.sn)
            self.points_total = 0
            self.points_done = 0
            self.current_point = None
            self.error = ""
        self.last_point_index = None
        self.capture_done_raised = False
        self._event(f"Run {run_code}: {info.length_mm}x{info.width_mm} mm, FOV {fov_x}x{fov_y} mm"
                    + (" (manual)" if manual else f", M_NO {info.m_no}") + f" -> {folder}")

        # step 5: send job to PLC
        self._set(State.SENDING)
        sn_numeric = int(info.sn) if info.sn.isdigit() and int(info.sn) <= 0xFFFFFFFF else 0
        if sn_numeric == 0:
            self._event(f"S/N {info.sn!r} is not numeric - PLC receives 0 in the S/N register", "WARN")
        self.plc.send_job(sn_numeric, info.length_mm, info.width_mm, fov_x, fov_y)
        self.wait_since = self.clock()
        self._set(State.WAIT_PLC)

    def _tick_wait_plc(self) -> None:
        st = self.plc.read_status()
        if st.status == STATUS_CAPTURE_REQUEST:
            with self._lock:
                self.points_total = st.total
            self.store.update_run(self.run_id, points_total=st.total)  # type: ignore[arg-type]
            self._set(State.CAPTURING, f"0/{st.total}")
            self.wait_since = self.clock()
            self._tick_capturing(st)
        elif self.clock() - self.wait_since > self.cfg.plc.start_timeout_sec:
            self._fail(f"PLC did not request the first capture within {self.cfg.plc.start_timeout_sec:.0f} s")

    def _tick_capturing(self, st=None) -> None:  # noqa: ANN001
        st = st or self.plc.read_status()

        # PLC moved on: drop our capture-done flag (in case the PLC does not clear it)
        if self.capture_done_raised and st.status != STATUS_CAPTURE_REQUEST:
            self.plc.set_capture_done(False)
            self.capture_done_raised = False

        if st.status == STATUS_CAPTURE_REQUEST and st.point_index != self.last_point_index:
            self._capture_point(st.point_index, st.row, st.col)
            self.wait_since = self.clock()
        elif st.status == STATUS_ALL_DONE:
            self._finish_run()
        elif self.clock() - self.wait_since > self.cfg.plc.move_timeout_sec:
            self._fail(f"No capture request from PLC for {self.cfg.plc.move_timeout_sec:.0f} s")

    def _capture_point(self, index: int, row: int, col: int) -> None:
        """Steps 8-10: both cameras in parallel -> files saved -> DB -> capture done (M1005) to PLC."""
        with self._lock:
            self.current_point = (row, col)
        # 1. all cameras at the same time (one short-lived thread each): trigger, save file, thumbnail
        def shoot(cam: Camera) -> tuple[str, str, int, int]:
            rel = self.images.image_rel_path(self.run_folder, self.run_base, self.run_sn, cam.side, row, col)
            w, h = cam.capture(self.images.abs_image(rel))
            return rel, self.images.make_thumbnail(rel), w, h

        futures = {cam: self._shooter.submit(shoot, cam) for cam in self.cameras}
        shots = {}
        for cam, fut in futures.items():
            try:
                shots[cam] = fut.result()
            except Exception as exc:
                for other in futures.values():
                    other.cancel()
                self._fail(f"Camera {cam.id} failed at r{row}c{col}: {exc}")
                return
        # 2. every picture is on disk -> write them to the DB
        for cam, (rel, thumb, w, h) in shots.items():
            self.store.add_image(run_id=self.run_id, side=cam.side, point_index=index, row=row, col=col,
                                 rel_path=rel, thumb_rel_path=thumb, width=w, height=h)
        # 3. only now tell the PLC it may move on (M1005)
        self.plc.set_capture_done(True)
        self.capture_done_raised = True
        self.last_point_index = index
        with self._lock:
            self.points_done += 1
            self.message = f"{self.points_done}/{self.points_total}"

    def _finish_run(self) -> None:
        """Steps 12-14."""
        self._set(State.FINISHING)
        self.plc.clear_start()
        self.plc.set_capture_done(False)
        run_id = self.run_id
        assert run_id is not None
        expected = self.points_total * len(self.cameras)
        found = self.store.count_images(run_id)
        if found != expected:
            self._fail(f"Image count mismatch: {found} saved, {expected} expected")
            return
        job = self.store.create_ai_job(run_id, self.images.ai_folder_path(self.run_folder))
        self.store.update_run(run_id, status="AI_PENDING")
        self._event(f"Capture complete ({found} images) - AI job #{job.id} queued")
        self._end_run()
        self._set(State.IDLE)
