r"""The inspection pipeline as ONE state machine, running in ONE worker thread.

All PLC traffic happens in this thread, except the heartbeat (own thread, see
_heartbeat_loop); the SLMP bus serialises requests with a lock. At each point the
cameras shoot in parallel (one helper thread per camera); this thread waits for
all of them, writes the DB and only then raises capture done.
The UI never calls the PLC: it sends commands (start/abort/reset) through a
queue and reads `snapshot()` - a copy of the state - on a timer.

Pipeline (see docs/pipeline.png):
  1-2  operator places PCB, S/N is entered/scanned
  3    shopfloor lookup (simulated shopfloor: P/N + size typed by the operator)
  4    create run (photos left from a stopped inspection of this board are deleted)
  5    AI PC: x, y read from the PLC; new P/N / mode / grid: stop -> start; then scan(S/N):
       it answers with the inspection ID ({S/N}, same board again {S/N}_2 ...); wait until it reports
       this ID as active (mode test: no scan, the app counts the rounds itself)
  6    send S/N (+ sizes) to the PLC, raise START
  7-11 loop: PLC capture request -> both cameras -> save + DB -> still at this point? -> capture done
       (a skipped point spoils the board: ERROR, but only after the machine has finished its route)
       (the AI PC reads the photos from the shared folder by itself)
  12   PLC home, ALL_DONE
  13   check image count
  14-15 wait for the result.json the AI PC writes into results_dir\{P/N}\{inspection ID}
  16   verdict -> DB -> shown in UI; the original photos of old boards are deleted (config: keep_photos_boards)
A run stays active until its result is there: only then the next board can start.
"""

from __future__ import annotations

import logging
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
from ..db import Run, Store
from ..devices.camera import Camera
from ..devices.plc import (
    STATUS_ALL_DONE,
    STATUS_CAPTURE_REQUEST,
    STATUS_IDLE,
    PlcError,
    PlcLink,
    PlcStatus,
)
from ..integrations.ai_pc import BARCODE_MODES, AiPc, AiPcError
from ..integrations.shopfloor import ProductInfo, Shopfloor, ShopfloorError
from ..simulation import names
from ..storage import ImageStore


class State(str, Enum):
    CONNECTING = "CONNECTING"
    IDLE = "IDLE"
    LOOKUP = "LOOKUP"
    AI_PREPARE = "AI_PREPARE"
    SENDING = "SENDING"
    WAIT_PLC = "WAIT_PLC"
    CAPTURING = "CAPTURING"
    FINISHING = "FINISHING"
    WAIT_AI = "WAIT_AI"
    ERROR = "ERROR"
    STOPPED = "STOPPED"


STATE_TEXT = {
    State.CONNECTING: "Connecting to PLC / cameras",
    State.IDLE: "Ready - enter S/N",
    State.LOOKUP: "Looking up product",
    State.AI_PREPARE: "Preparing the AI PC",
    State.SENDING: "Sending job to PLC",
    State.WAIT_PLC: "Waiting for PLC",
    State.CAPTURING: "Capturing",
    State.FINISHING: "Checking images",
    State.WAIT_AI: "Waiting for the AI result",
    State.ERROR: "Error - press Reset",
    State.STOPPED: "Stopped",
}

SETTING_FOV_X = "fov_x_mm"
SETTING_FOV_Y = "fov_y_mm"
SETTING_AI_TIMEOUT = "ai_result_timeout_sec"
SETTING_LOG_DAYS = "log_keep_days"
SETTING_IMAGE_FORMAT = "image_format"  # png | bmp
SETTING_FOV_TO_PLC = "fov_to_plc"   # "1" once an admin has saved the FOV: from then on it is kept in the PLC

AI_POLL_SEC = 0.4          # status / result polling by the worker thread
AI_MONITOR_SEC = 3.0       # AI PC chip in the header (own thread)
AI_IDLE_GRACE_SEC = 5.0    # AI PC idle without a result for this long = the inspection was lost
AI_SHUTDOWN_STOP_SEC = 3.0
PHOTO_CLEANUP_SEC = 5.0    # retry photos that could not be deleted (one board at a time, only while idle)
RECHECK_SEC = 0.1          # an unexpected point number is read twice before the board is given up

log = logging.getLogger("aoi.workflow")


def _ms(since: float) -> float:
    return (time.perf_counter() - since) * 1000


@dataclass
class StartRequest:
    sn: str
    manual_length_mm: Optional[float] = None
    manual_width_mm: Optional[float] = None
    manual_pn: str = ""  # P/N typed by the operator (used in the folder name)


@dataclass
class Snapshot:
    state: State
    state_text: str
    message: str
    plc_connected: bool
    cameras: dict[str, bool]           # side -> ready
    run_id: Optional[int]
    last_run_id: Optional[int]
    points_done: int
    points_total: int
    current_point: Optional[tuple[int, int]]
    error: str
    events: list[str] = field(default_factory=list)
    ai_online: bool = False
    ai_text: str = ""
    plc_fov: Optional[float] = None   # mm, as last read from the PLC
    simulated: frozenset[str] = frozenset()   # parts that are not real now, see simulation.py

    @property
    def cameras_ready(self) -> bool:
        return all(self.cameras.values())

    @property
    def running(self) -> bool:
        """A board is in work (from S/N entry to the AI result): settings are locked, closing asks first."""
        return self.run_id is not None or self.state not in (
            State.CONNECTING, State.IDLE, State.ERROR, State.STOPPED)


class Workflow:
    def __init__(
        self,
        cfg: AppConfig,
        store: Store,
        plc: PlcLink,
        cameras: list[Camera],
        shopfloor: Shopfloor,
        images: ImageStore,
        ai: AiPc,
        clock: Callable[[], float] = time.time,
        simulated: frozenset[str] = frozenset(),
    ):
        self.cfg = cfg
        self.store = store
        self.plc = plc
        self.cameras = cameras
        self.shopfloor = shopfloor
        self.images = images
        self.ai = ai
        self.simulated = simulated                   # which of the devices above are simulated (set_devices)
        # (P/N, x, y, mode) of the session WE started on the AI PC; None = stop + start before the next board
        self.ai_session: Optional[tuple[str, int, int, str]] = None
        self.ai_wanted: tuple[str, int, int, str] = ("", 0, 0, "")
        self.ai_step = ""                            # check -> stopping -> starting -> scanning
        self.ai_since = 0.0
        self.ai_next_poll = 0.0
        self.ai_idle_since: Optional[float] = None
        self.inspection_id = ""                     # {S/N}, same board again {S/N}_2 ...
        self.plc_fov: Optional[float] = None
        self.ai_online = False
        self.ai_text = "not checked yet"
        self._ai_thread: Optional[threading.Thread] = None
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
        self._plc_job: tuple = ()
        self.run_folder = ""  # {P/N}_{S/N}; photos in <run_folder>_T and _B
        self.round_no = 1     # 2, 3 ... = same board again: <run_folder>_T_2 ...
        self.points_total = 0
        self.points_done = 0
        self.current_point: Optional[tuple[int, int]] = None
        self.last_point_index: Optional[int] = None
        self.capture_done_raised = False
        self.point_error = ""           # why the photos of this board cannot be used, see _spoil_board
        self._timing: dict[str, float] = {}         # ms, collected for the next point's log line
        self._ack_at = self._poll_at = 0.0          # perf_counter
        self._marks: dict[str, float] = {}          # board milestones, perf_counter
        self._cleanup_at, self._cleanup_id = 0.0, 0
        self._cleanup_warned: set[int] = set()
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
        self._ai_thread = threading.Thread(target=self._ai_monitor_loop, name="ai-monitor", daemon=True)
        self._ai_thread.start()

    def shutdown(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        if self._hb_thread:
            self._hb_thread.join(timeout=2)
        self._stop_ai(AI_SHUTDOWN_STOP_SEC)  # closing the app always stops the AI PC too
        self._shooter.shutdown(wait=True, cancel_futures=True)
        if self.run_id is not None and not (self._thread and self._thread.is_alive()):
            self._abort_run()  # else: done when this board runs again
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

    def request_send_fov(self) -> None:
        """Settings saved: bring the FOV into the PLC (now, or as soon as it is connected and not moving)."""
        self.store.set_setting(SETTING_FOV_TO_PLC, "1")
        self._commands.put(("fov", None))

    def set_devices(self, simulated: frozenset[str], devices: dict[str, Any]) -> bool:
        """Swap real <-> simulated devices ("ai", "shopfloor", "plc", "camera"); refused while a board is in work."""
        if self.snapshot().running:
            return False
        self._commands.put(("devices", (simulated, devices)))
        return True

    def snapshot(self) -> Snapshot:
        with self._lock:
            return Snapshot(
                state=self.state,
                state_text=STATE_TEXT[self.state],
                message=self.message,
                plc_connected=self.plc.connected,
                cameras={c.side: self._cam_ready(c) for c in self.cameras},
                run_id=self.run_id,
                last_run_id=self.last_run_id,
                points_done=self.points_done,
                points_total=self.points_total,
                current_point=self.current_point,
                error=self.error,
                events=list(self.events)[-50:],
                ai_online=self.ai_online,
                ai_text=self.ai_text,
                plc_fov=self.plc_fov,
                simulated=self.simulated,
            )

    @property
    def fov(self) -> tuple[float, float]:
        return (
            self.store.get_float(SETTING_FOV_X, self.cfg.default_fov_x_mm),
            self.store.get_float(SETTING_FOV_Y, self.cfg.default_fov_y_mm),
        )

    @property
    def ai_result_timeout(self) -> float:
        return self.store.get_float(SETTING_AI_TIMEOUT, self.cfg.ai.result_timeout_sec)

    @property
    def ai_is_mock(self) -> bool:
        return bool(getattr(self.ai, "is_mock", False))

    @property
    def barcode_mode(self) -> str:
        """scan = we send the S/N. test (config.yaml only) = the AI PC reads it from the folder name."""
        return self.cfg.ai.barcode_mode if self.cfg.ai.barcode_mode in BARCODE_MODES else "scan"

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
        log.log({"WARN": logging.WARNING, "ERROR": logging.ERROR}.get(level, logging.INFO), "%s%s",
                f"run {self.run_id}: " if self.run_id is not None else "", text)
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
        had_run = self.run_id is not None
        if self.run_id is not None:
            self.store.update_run(self.run_id, status="ERROR", error=message, finished_at=datetime.now())
            self._end_run()
        try:
            if self.plc.connected:
                self.plc.clear_start()
                self.plc.set_capture_done(False)
        except Exception:
            pass
        if had_run:
            self._stop_ai()  # after the PLC: the AI PC must not keep waiting for photos of this board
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
            except AiPcError as exc:
                self._fail(str(exc))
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
            plc = self.plc
            if not plc.connected:
                continue
            try:
                before = self.plc_link_status
                self.plc_link_status = plc.heartbeat()
                self.last_heartbeat = self.clock()
                if self.plc_link_status == 2 and before != 2:  # normal heartbeats are not logged
                    log.warning("PLC reports a heartbeat timeout (link status 2)")
            except Exception as exc:
                if plc is self.plc and plc.connected:  # else closed on purpose (_swap_devices)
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
                    continue
                self._event("Board stopped by the operator", "WARN")
                if self.plc.connected:
                    self.plc.clear_start()
                    self.plc.set_capture_done(False)
                self._stop_ai()
                self._abort_run()
                with self._lock:
                    self.error = ""
                self._set(State.IDLE)
            elif cmd == "devices":
                if self.run_id is not None:
                    self._event("Simulation not changed: a board is in work", "WARN")
                    continue
                self._swap_devices(*arg)
            elif cmd == "fov":
                if self.plc.connected and self.run_id is None:
                    self._sync_fov()
            elif cmd == "reset":
                if self.state == State.ERROR:
                    with self._lock:
                        self.error = ""
                    # a camera that failed is opened again first
                    ready = self.plc.connected and all(self._cam_ready(c) for c in self.cameras)
                    self._set(State.IDLE if ready else State.CONNECTING)

    def _swap_devices(self, simulated: frozenset[str], devices: dict[str, Any]) -> None:
        """Worker thread only, no board in work. PLC and cameras then connect like at program start."""
        if "ai" in devices:
            self._stop_ai()
            self.ai = devices["ai"]
            self.ai_online, self.ai_text = False, "not checked yet"
        if "shopfloor" in devices:
            self.shopfloor = devices["shopfloor"]
        if "plc" in devices or "camera" in devices:
            old_plc, old_cameras = self.plc, self.cameras
            self.plc = devices.get("plc", old_plc)
            old_plc.close()
            if "camera" in devices:
                self.cameras = devices["camera"]
                for cam in old_cameras:
                    try:
                        cam.close()
                    except Exception as exc:
                        self._event(f"{cam.id} not closed: {exc}", "WARN")
            self.plc_fov = self.plc_link_status = self._hb_error = None
            self.connect_attempts, self.next_connect_at = 0, 0.0
            with self._lock:
                self.error = ""
        self.simulated = simulated
        self._event(f"Simulated: {names(simulated) or 'nothing, all devices are real'}")
        if "plc" in devices or "camera" in devices:
            self._set(State.CONNECTING)

    # ---------------------------------------------------------------- states
    def _tick(self) -> None:
        if self.state == State.CONNECTING:
            self._tick_connecting()
        elif self.state == State.AI_PREPARE:
            self._tick_ai_prepare()
        elif self.state == State.WAIT_AI:
            self._tick_wait_ai()
        elif self.state == State.WAIT_PLC:
            self._tick_wait_plc()
        elif self.state == State.CAPTURING:
            self._tick_capturing()
        elif self.state == State.IDLE and self.clock() >= self._cleanup_at:
            self._cleanup_at = self.clock() + PHOTO_CLEANUP_SEC
            self._photo_cleanup()

    def _tick_connecting(self) -> None:
        """PLC and every camera on their own: one that fails does not hide the state of the others."""
        if self.clock() < self.next_connect_at:
            return
        failed = []
        # cameras first: opening them holds up the heartbeat (3 s seen), the PLC would report a lost PC
        for cam in self.cameras:
            if self._stop.is_set():
                return
            if not self._cam_ready(cam):
                try:
                    cam.open()
                except Exception as exc:
                    failed.append(f"Camera {cam.side}: {exc}")
        if not self.plc.connected:
            try:
                self.plc.connect()
                self.plc.clear_start()
                self.plc.set_capture_done(False)
                self._event(f"PLC connected ({self.cfg.plc.host}:{self.cfg.plc.port})" if "plc" not in self.simulated
                            else "Simulated PLC connected")
                self._sync_fov()
            except Exception as exc:
                self.plc.close()
                failed.append(f"PLC: {exc}")
        if failed:
            self._schedule_reconnect()
            text = f"Not connected - {' / '.join(failed)}; retry #{self.connect_attempts}"
            log.warning(text)
            with self._lock:
                self.message = text
            return
        self.connect_attempts = 0
        with self._lock:
            self.error = ""
        self._set(State.IDLE)

    def _sync_fov(self) -> bool:
        """The FOV of the Settings screen is the master: write it when the PLC has another value.

        Called after Save, after every (re)connect (the PLC forgets it at power-off) and before every
        board. Nothing is written until an admin has saved the FOV in Settings once, and never while
        the machine moves. False = the PLC still has another FOV."""
        want_x, want_y = self.fov
        self.plc_fov = self.plc.read_fov()
        if self.plc_fov == want_x:
            return True
        if self.store.get_setting(SETTING_FOV_TO_PLC) != "1":
            self._event(f"PLC FOV is {self.plc_fov:g} mm, Settings has {want_x:g} mm: "
                        "press Save in Settings to send it", "WARN")
            return True  # the PLC works with its own value
        if self.plc.read_status().status != STATUS_IDLE:
            self._event("FOV not sent: the PLC is moving", "WARN")
            return False
        old = self.plc_fov
        self.plc.write_fov(want_x, want_y)
        self.plc_fov = self.plc.read_fov()
        ok = self.plc_fov == want_x
        self._event(f"FOV sent to the PLC: {old:g} -> {want_x:g} mm" if ok
                    else f"PLC did not take the FOV: sent {want_x:g}, it has {self.plc_fov:g} mm",
                    "INFO" if ok else "ERROR")
        return ok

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
        if not self._sync_fov():
            self._fail(f"FOV of the PLC ({self.plc_fov:g} mm) differs from Settings ({self.fov[0]:g} mm)")
            return
        fov_x, fov_y = self.fov
        if self.plc.cfg.protocol == "excel" and self.plc_fov:
            fov_x = fov_y = self.plc_fov  # record what the PLC really uses
        folder = self.images.board_base(info.p_no, info.sn, self.ai_is_mock)
        run_code = self.store.free_run_code(self.images.board_base(info.p_no, info.sn))  # unique per inspection; the folder is shared
        run = self.store.create_run(
            run_code=run_code, sn=info.sn, m_no=info.m_no, p_no=info.p_no, model=info.model,
            pcb_length_mm=info.length_mm, pcb_width_mm=info.width_mm,
            fov_x_mm=fov_x, fov_y_mm=fov_y, manual=manual, folder=folder,
        )
        with self._lock:
            self.run_id = run.id
            self.run_sn = info.sn
            self.run_folder = folder
            self.points_total = 0
            self.points_done = 0
            self.current_point = None
            self.error = ""
        self.last_point_index = None
        self.capture_done_raised = False
        self.point_error = ""
        self._marks = {"start": time.perf_counter()}
        self._event(f"Run {run_code}: {info.length_mm}x{info.width_mm} mm, FOV {fov_x}x{fov_y} mm"
                    + (" (manual)" if manual else f", M_NO {info.m_no}") + f" -> {folder}")

        # step 5: AI PC first - it must know the board before the first photo is written
        self._plc_job = (info.sn, info.length_mm, info.width_mm, fov_x, fov_y)
        x, y = self.plc.read_grid(info.length_mm, info.width_mm, fov_x, fov_y)
        if x < 1 or y < 1:
            self._fail(f"PLC gives no capture grid (x={x}, y={y}): set the board size and FOV on the HMI")
            return
        self.store.update_run(run.id, grid_x=x, grid_y=y, barcode_mode=self.barcode_mode, mock_ai=self.ai_is_mock,
                              simulated=names(self.simulated))
        if not self._prepare_round(info.p_no, info.sn, folder):
            return
        self.ai_wanted = (self.images.part_name(info.p_no), x, y, self.barcode_mode)
        self._ai_go("check")
        self._set(State.AI_PREPARE, f"P/N {self.ai_wanted[0]}, x={x}, y={y}, mode {self.barcode_mode}")

    def _prepare_round(self, p_no: str, sn: str, folder: str) -> bool:
        """Which round is this, and are its photo folders empty? Before the AI PC hears of the board.

        A stopped inspection leaves photos without a result; the AI PC gives the same round again and would
        mix them with the new ones, so they are deleted. Any other photos there are never touched."""
        if self.images.split_inspection(sn)[1] > 1:
            self._fail(f"S/N {sn} ends like a repeat number (_2, _3 ...): not allowed by the AI PC")
            return False
        self.round_no = self.images.next_round(p_no, sn, self.ai_is_mock)
        self.inspection_id = self.images.inspection_id(sn, self.round_no)
        old = self.images.round_photos(folder, self.round_no)
        if old and not self.store.is_unfinished_round(folder, self.inspection_id):
            self._fail(f"{old[0].parent} already has photos that are not from a stopped inspection: "
                       "move them away first")
            return False
        try:
            self._delete_round(folder, self.inspection_id)
        except OSError as exc:
            self._fail(f"Cannot delete the photos of the stopped inspection: {exc}")
            return False
        if old:
            self._event(f"{len(old)} photos of the stopped inspection {self.inspection_id} deleted")
        return True

    def _delete_round(self, folder: str, inspection_id: str) -> int:
        n = self.images.delete_round(folder, self.images.split_inspection(inspection_id)[1])
        for thumb in self.store.forget_round_images(folder, inspection_id):
            self.images.abs_thumb(thumb).unlink(missing_ok=True)
        return n

    def _abort_run(self) -> None:
        """Stop button or app closed (the AI PC is already stopped): the board gets no result, so its photos are
        useless and are deleted. After an ERROR they are kept, to find the cause (see _prepare_round)."""
        run = self.store.get_run(self.run_id) if self.run_id is not None else None
        if run is None:
            return
        self.store.update_run(run.id, status="ABORTED", finished_at=datetime.now())
        if run.inspection_id:  # else no photo was taken yet
            try:
                if self.images.has_result(self.images.result_dir(run.p_no or "", run.inspection_id, bool(run.mock_ai))):
                    self._event(f"The AI PC had already finished {run.inspection_id}: photos kept", "WARN")
                else:
                    self._event(f"{self._delete_round(run.folder, run.inspection_id)} photos of the stopped board deleted")
            except OSError as exc:
                self._event(f"Photos not deleted, will be done when this board runs again: {exc}", "WARN")
        self._end_run()

    # ------------------------------------------------------------------ AI PC
    def _ai_monitor_loop(self) -> None:
        """Only for the AI PC chip on the screen; own thread because an absent AI PC answers slowly."""
        while not self._stop.is_set():
            ai = self.ai
            try:
                st = ai.status()
                online, text = True, str(st.get("state", "?"))
                if st.get("last_error"):
                    text += f" - {st['last_error']}"
            except Exception as exc:
                online, text = False, str(exc)
            if ai is self.ai:
                self.ai_online, self.ai_text = online, text
            self._stop.wait(AI_MONITOR_SEC)

    def _stop_ai(self, timeout_sec: Optional[float] = None) -> None:
        """Best effort stop; the next board then begins with stop + start anyway."""
        self.ai_session = None
        try:
            self.ai.stop(timeout_sec)
        except Exception as exc:
            self._event(f"Stop not confirmed: {exc}", "WARN")

    def _ai_go(self, step: str) -> None:
        self.ai_step = step
        self.ai_since = self.clock()
        self.ai_next_poll = 0.0

    def _tick_ai_prepare(self) -> None:
        """check -> (new P/N, mode or grid: stopping -> starting) -> scanning -> PLC START."""
        if self.clock() < self.ai_next_poll:
            return
        self.ai_next_poll = self.clock() + AI_POLL_SEC
        part, x, y, mode = self.ai_wanted
        st = self.ai.status()
        state = st.get("state")
        ours = (state in ("starting", "waiting", "inspecting") and st.get("part_number") == part
                and st.get("barcode_mode") == mode)

        if state == "training":
            self._fail("AI PC is training a model: wait until it has finished")
            return
        if self.ai_step == "check":
            if ours and self.ai_session == self.ai_wanted:
                self._ai_scan()
            else:
                self.ai_session = None
                self._event("AI PC: stop")
                self.ai.stop()
                self._ai_go("stopping")
        elif self.ai_step == "stopping":
            if state == "idle":
                self._event(f"AI PC: start {part}, x={x}, y={y}, mode {mode}")
                self.ai.start(part, x, y, mode)
                self._ai_go("starting")
        elif state == "error" or st.get("last_error"):
            self._fail(f"AI PC: {st.get('last_error') or 'state error'}")
            return
        elif self.ai_step == "starting":
            if ours and st.get("ready"):
                self.ai_session = self.ai_wanted
                self._ai_scan()
        elif self.ai_step == "scanning":
            if ours and st.get("ready") and st.get("serial") == self.inspection_id:
                self._event(f"AI PC received S/N {self.run_sn}, inspection {self.inspection_id}")
                self._start_plc()
        if self.state == State.AI_PREPARE and self.clock() - self.ai_since > self.cfg.ai.ready_timeout_sec:
            self._fail(f"AI PC: no answer while {self.ai_step} for {self.cfg.ai.ready_timeout_sec:.0f} s "
                       f"(state {state})")

    def _ai_scan(self) -> None:
        """The AI PC is ready for this P/N: tell it the S/N (mode test: it takes it from the folder name)."""
        if self.ai_wanted[3] == "test":
            self.store.update_run(self.run_id, inspection_id=self.inspection_id)
            self._start_plc()
            return
        letters = not (self.run_sn.isascii() and self.run_sn.isdigit())
        if letters and self.ai_is_mock:
            self._event(f"S/N {self.run_sn}: accepted by the simulated AI PC, the real one takes digits only", "WARN")
        try:
            given = self.ai.scan(self.run_sn).get("accepted_inspection_id") or ""
        except AiPcError as exc:
            if exc.code == 400 and letters:
                self._fail(f"S/N {self.run_sn} refused: the AI PC takes S/Ns with digits only ({exc})")
                return
            raise
        sn, round_no = self.images.split_inspection(given)
        if sn != self.run_sn:
            self._fail(f"AI PC gave no valid inspection ID for {self.run_sn} ({given!r}): it needs windows_ipc v3")
            return
        if round_no != self.round_no:  # it also counts rounds used for training
            self._event(f"AI PC gives round {round_no}, expected {self.round_no}", "WARN")
            if self.images.round_photos(self.run_folder, round_no):
                self._fail(f"The photo folders of {given} are not empty")
                return
        self.inspection_id, self.round_no = given, round_no
        self.store.update_run(self.run_id, inspection_id=given)
        self._ai_go("scanning")

    def _tick_wait_ai(self) -> None:
        """The inspection ID is new for every inspection, so its result can only be this one."""
        if self.clock() < self.ai_next_poll:
            return
        self.ai_next_poll = self.clock() + AI_POLL_SEC
        name = self.images.result_dir(self.ai_wanted[0], self.inspection_id, self.ai_is_mock)
        data = self.images.read_result(name)
        if data is not None:
            self._save_result(name, data)
            return
        waited = self.clock() - self.ai_since
        if waited > self.ai_result_timeout:
            self._fail(f"No result from the AI PC in {name} "
                       f"within {self.ai_result_timeout:.0f} s")
            return
        try:
            st = self.ai.status()
        except AiPcError as exc:  # short network problem: keep waiting until the timeout
            with self._lock:
                self.message = str(exc)
            return
        with self._lock:
            self.message = f"AI PC {st.get('state')}, {waited:.0f} s"
        if st.get("state") == "error" or st.get("last_error"):
            self._fail(f"AI PC: {st.get('last_error') or 'state error'}")
        elif st.get("state") in ("idle", "training"):
            self.ai_idle_since = self.ai_idle_since or self.clock()
            if self.clock() - self.ai_idle_since > AI_IDLE_GRACE_SEC:
                self._fail(f"AI PC ended the inspection without a result (state {st.get('state')})")
        else:
            self.ai_idle_since = None

    def _save_result(self, name: str, data: dict) -> None:
        """result.json -> DB. Anything unexpected is an error, never a silent OK."""
        run_id = self.run_id
        assert run_id is not None
        if data.get("part_number") != self.ai_wanted[0] or data.get("board_name") != self.inspection_id:
            self._fail(f"{name}: result is for {data.get('part_number')} / {data.get('board_name')}, not this board")
            return
        patches = data.get("patches") or {}
        keys = {img.id: f"r{img.row + 1}c{img.col + 1}_{self.images.side_suffix(img.side)}"
                for img in self.store.list_images(run_id)}
        verdict = data.get("board_label")
        if (verdict not in ("OK", "NG") or set(patches) != set(keys.values())
                or not set(patches.values()) <= {"OK", "NG"}):
            self._fail(f"{name}: incomplete result (board_label {verdict!r}, {len(patches)} of {len(keys)} photos)")
            return
        self.store.save_ai_result(run_id, verdict, name, data,
                                  {i: patches[k] for i, k in keys.items()},
                                  delete_photos=self.cfg.keep_photos_boards is not None)
        self._event(f"AI result: {verdict} ({name})")
        m = self._marks
        if {"start", "plc", "captured"} <= m.keys():
            log.info("TIMING run %s board, seconds: ai_ready=%.1f capture=%.1f ai_result=%.1f", run_id,
                     m["plc"] - m["start"], m["captured"] - m["plc"], time.perf_counter() - m["captured"])
        self._cleanup_id = 0
        self._photo_cleanup()
        self._end_run()
        self._set(State.IDLE)

    def _photo_cleanup(self) -> None:
        """Original photos of all but the newest boards: one board per call, after every result and while idle
        (photos that were in use, or a smaller number in config.yaml)."""
        if self.cfg.keep_photos_boards is None:
            return
        run = self.store.next_photo_cleanup(self.cfg.keep_photos_boards, self._cleanup_id)
        self._cleanup_id = run.id if run is not None else 0
        if run is not None:
            self._delete_photos(run)

    def _delete_photos(self, run: Run) -> None:
        """Delete the original photos of a board, for good. Only when its result and all 4 stitched images are there
        and readable; only files of this run. Never raises: a finished board must not become an error."""
        try:
            missing = self.images.missing_mosaics(run.result_dir or "")
            photos = self.store.current_images(run.id)  # without files that a later run has overwritten
            if missing:
                raise OSError(f"stitched image missing or damaged: {', '.join(missing)}")
            self.images.delete_photos([i.rel_path for i in photos])
            self.store.update_run(run.id, photos_deleted=True)
        except Exception as exc:
            if run.id not in self._cleanup_warned:
                self._cleanup_warned.add(run.id)
                self._event(f"Photos of {run.run_code} not deleted yet: {exc}", "WARN")
            return
        self._event(f"{len(photos)} original photos of {run.run_code} deleted (result and stitched images are complete)")

    # -------------------------------------------------------------- PLC + cameras
    def _start_plc(self) -> None:
        """Step 6: send the job to the PLC."""
        self._set(State.SENDING)
        sn, length_mm, width_mm, fov_x, fov_y = self._plc_job
        sn_numeric = int(sn) if sn.isdigit() and int(sn) <= 0xFFFFFFFF else 0
        if sn_numeric == 0:
            self._event(f"S/N {sn!r} does not fit the PLC register - PLC receives 0", "WARN")
        self.plc.send_job(sn_numeric, length_mm, width_mm, fov_x, fov_y)
        self.wait_since = self.clock()
        self._marks["plc"] = self._ack_at = self._poll_at = time.perf_counter()
        self._timing = {}
        self._set(State.WAIT_PLC)

    def _tick_wait_plc(self) -> None:
        st = self.plc.read_status()
        if st.status == STATUS_CAPTURE_REQUEST:
            with self._lock:
                self.points_total = st.total
            self.store.update_run(self.run_id, points_total=st.total)  # type: ignore[arg-type]
            _, x, y, _ = self.ai_wanted
            if st.total != x * y:
                self._event(f"PLC has {st.total} points but the AI PC was told {x} x {y}", "WARN")
            self._set(State.CAPTURING, f"0/{st.total}")
            self.wait_since = self.clock()
            self._tick_capturing(st)
        elif self.clock() - self.wait_since > self.cfg.plc.start_timeout_sec:
            self._fail(f"PLC did not request the first capture within {self.cfg.plc.start_timeout_sec:.0f} s")

    def _tick_capturing(self, st=None) -> None:  # noqa: ANN001
        st = st or self.plc.read_status()
        self._timing["poll_max"] = max(self._timing.get("poll_max", 0.0), _ms(self._poll_at))
        self._poll_at = time.perf_counter()
        new_point = st.status == STATUS_CAPTURE_REQUEST and st.point_index != self.last_point_index

        # PLC moved on: drop our capture-done flag (the real PLC does not clear it). Also when it is already at the
        # next point, or that point would not wait for its photos.
        if self.capture_done_raised and (new_point or st.status != STATUS_CAPTURE_REQUEST):
            t0 = time.perf_counter()
            self.plc.set_capture_done(False)
            self.capture_done_raised = False
            self._timing["done_off"] = _ms(t0)

        if new_point:
            self._new_point(st)
            self.wait_since = self.clock()
        elif st.status == STATUS_ALL_DONE:
            self._finish_run()
        elif self.clock() - self.wait_since > self.cfg.plc.move_timeout_sec:
            self._fail(self.point_error or f"No capture request from PLC for {self.cfg.plc.move_timeout_sec:.0f} s")

    def _new_point(self, st: PlcStatus) -> None:
        """The points must come one by one. A gap means that the PLC did not wait for the photos."""
        expected = self.plc.first_point if self.last_point_index is None else self.last_point_index + 1
        if not self.point_error and st.point_index != expected:
            time.sleep(RECHECK_SEC)
            st = self.plc.read_status()
            if st.status != STATUS_CAPTURE_REQUEST or st.point_index == self.last_point_index:
                return  # was only a wrong reading; the next poll decides
            if st.point_index != expected:
                no = 1 - self.plc.first_point  # shown from 1
                self._spoil_board(f"PLC is at point {st.point_index + no}, expected point {expected + no}: "
                                  "it did not wait for the photos")
        if self.point_error:
            self._pass_point(st.point_index)
        else:
            self._capture_point(st.point_index, st.row, st.col)

    def _spoil_board(self, reason: str) -> None:
        """The photos cannot be trusted: tell the operator now and take no more. The machine still gets its signals:
        stopped here it would wait for M1005 in the middle of the board. ERROR comes when it has finished."""
        self.point_error = reason
        self._event(f"{reason}. No more photos of this board; the machine finishes its route", "ERROR")
        with self._lock:
            self.error = reason

    def _pass_point(self, index: int) -> None:
        self.plc.set_capture_done(True)
        self.capture_done_raised = True
        self.last_point_index = index

    def _capture_point(self, index: int, row: int, col: int) -> None:
        """Steps 8-10: both cameras in parallel -> files saved -> DB -> capture done (M1005) to PLC."""
        begin = time.perf_counter()
        times = {"move": (begin - self._ack_at) * 1000, **self._timing}
        self._timing = {}
        with self._lock:
            self.current_point = (row, col)
        # 1. all cameras at the same time (one short-lived thread each): trigger, save file, thumbnail
        def shoot(cam: Camera) -> tuple[str, str, int, int, dict[str, float]]:
            rel = self.images.image_rel_path(self.run_folder, self.run_sn, cam.side, row, col, self.round_no)
            cam.photo = None
            w, h = cam.capture(self.images.abs_image(rel))
            photo, cam.photo = cam.photo, None
            t0 = time.perf_counter()
            thumb = self.images.make_thumbnail(rel, photo)
            return rel, thumb, w, h, {**getattr(cam, "timing", {}), "thumb": _ms(t0)}

        futures = {cam: self._shooter.submit(shoot, cam) for cam in self.cameras}
        shots, failed = {}, []
        for cam, fut in futures.items():
            try:
                shots[cam] = fut.result()
            except Exception as exc:
                failed.append(f"Camera {cam.side} failed at r{row + 1}c{col + 1}: {exc}")
        if failed:
            self._spoil_board(" / ".join(failed))
            self._pass_point(index)
            return
        # 2. every picture is on disk -> write them to the DB, all or none
        t0 = time.perf_counter()
        self.store.add_images([dict(run_id=self.run_id, side=cam.side, point_index=index, row=row, col=col,
                                    rel_path=rel, thumb_rel_path=thumb, width=w, height=h)
                               for cam, (rel, thumb, w, h, _) in shots.items()])
        times["db"] = _ms(t0)
        # 3. was the machine still at this point? Else the photos can be blurred or of another place
        t0 = time.perf_counter()
        st = self.plc.read_status()
        times["check"] = _ms(t0)
        self.last_point_index = index
        if st.status != STATUS_CAPTURE_REQUEST or st.point_index != index:
            self._spoil_board(f"PLC left point {index + 1 - self.plc.first_point} while the photos were taken")
            return
        # 4. only now tell the PLC it may move on (M1005)
        t0 = time.perf_counter()
        self.plc.set_capture_done(True)
        self.capture_done_raised = True
        times["done_on"] = _ms(t0)
        self._ack_at = self._poll_at = time.perf_counter()
        for cam, shot in shots.items():
            times |= {f"{cam.side}_{k}": v for k, v in shot[4].items()}
        log.info("TIMING run %s point %d/%d r%dc%d, ms: %s total=%.0f", self.run_id, self.points_done + 1,
                 self.points_total, row + 1, col + 1, " ".join(f"{k}={v:.0f}" for k, v in times.items()), _ms(begin))
        with self._lock:
            self.points_done += 1
            self.message = f"{self.points_done}/{self.points_total}"

    def _finish_run(self) -> None:
        """Steps 12-13."""
        self._set(State.FINISHING)
        self.plc.clear_start()
        self.plc.set_capture_done(False)
        run_id = self.run_id
        assert run_id is not None
        if self.point_error:
            self._fail(self.point_error)
            return
        expected = self.points_total * len(self.cameras)
        found = self.store.count_images(run_id)
        if found != expected:
            self._fail(f"Image count mismatch: {found} saved, {expected} expected "
                       f"(PLC finished after point {self.points_done} of {self.points_total})")
            return
        self.store.update_run(run_id, status="AI_PENDING")
        self._marks["captured"] = time.perf_counter()
        self._event(f"Capture complete ({found} images)")
        self.ai_idle_since = None
        self._ai_go("result")
        self._set(State.WAIT_AI)
