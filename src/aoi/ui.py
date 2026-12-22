"""Operator UI (NiceGUI). One page, four tabs: Run, History, Devices, Settings.

The UI only reads `workflow.snapshot()` and the database, and sends commands
to the workflow. It never talks to the PLC or cameras directly.
"""

from __future__ import annotations

import logging
import shutil
import time

from nicegui import ui

from .admin import MIN_LENGTH
from .app import Context
from .config import CameraConfig
from .core.workflow import (
    SETTING_AI_TIMEOUT,
    SETTING_FOV_X,
    SETTING_FOV_Y,
    SETTING_IMAGE_FORMAT,
    SETTING_LOG_DAYS,
    StartRequest,
    State,
)
from .db import Image, Run
from .logfiles import DEFAULT_KEEP_DAYS
from .scanner import SCAN_JS, SN_AREA, sn_error
from .simulation import AUTO_PARTS, allowed, fov_goes_to_plc, names
from .storage import IMAGE_FORMATS, MOCK, ImageStore

log = logging.getLogger("aoi.ui")

RESULT_COLOR = {"OK": "positive", "NG": "negative"}
STATE_COLOR = {
    State.IDLE: "positive", State.ERROR: "negative", State.CONNECTING: "warning",
    State.CAPTURING: "primary", State.WAIT_PLC: "primary", State.SENDING: "primary",
    State.LOOKUP: "primary", State.FINISHING: "primary", State.STOPPED: "grey",
    State.AI_PREPARE: "primary", State.WAIT_AI: "primary",
}


def thumb_url(img: Image) -> str:
    # ?v= : a board inspected again overwrites its files, the browser must not show the old ones
    return f"/media/thumbs/{img.thumb_rel_path or img.rel_path}?v={img.id}"


def image_url(img: Image) -> str:
    return f"{media_url('images', img.rel_path)}?v={img.id}"


ADMIN_IDLE_SEC = 300   # Settings lock themselves after this time without a change


def media_url(kind: str, rel: str) -> str:
    """kind = images | results; see install() in app.py"""
    return f"/media/mock_{kind}/{rel[len(MOCK):]}" if rel.startswith(MOCK) else f"/media/{kind}/{rel}"


SIDE_LABEL = {"TOP": "T - top", "BOTTOM": "B - bottom"}
TILE_PX = 180          # every camera thumbnail is shown at TILE_PX x TILE_PX (images are square, 4504 x 4504)
IMAGE_AREA = "h-[calc(100vh-330px)] min-h-[360px]"   # fixed-height F / B panels; they scroll inside


VIEWS = {"photos": "Camera photos", "binary_overlay": "AI: defects marked", "original": "AI: stitched"}


def open_image_dialog(img: Image, rotate: int = 0, deleted: bool = False) -> None:
    """One camera photo in full size, with its OK / NG. Turned like in the grid; Download gives the original file.
    deleted: the original is gone (board finished), only the small preview is left."""
    with ui.dialog() as dialog, ui.card().classes("w-[90vw] max-w-none"):
        with ui.row().classes("w-full items-center"):
            ui.label(f"{SIDE_LABEL.get(img.side, img.side)}  r{img.row + 1}c{img.col + 1}  -  "
                     f"{img.rel_path.split('/')[-1]}").classes("text-lg")
            if img.result:
                ui.badge(img.result, color=RESULT_COLOR.get(img.result, "grey")).classes("text-base")
            ui.space()
            if deleted:
                ui.label("Small preview only: the original photo of this older board was deleted") \
                    .classes("text-orange-600 text-sm")
            else:
                ui.button("Download", icon="download",
                          on_click=lambda: ui.navigate.to(f"/api/images/{img.id}/file", new_tab=True)).props("flat")
            ui.button(icon="close", on_click=dialog.close).props("flat round")
        px = "min(86vw, calc(100vh - 150px))"   # square: a turned picture must not cover the buttons above
        ui.image(thumb_url(img) if deleted else image_url(img)).props("no-transition fit=contain").classes("self-center shrink-0") \
            .style(f"width:{px};height:{px};transform:rotate({rotate}deg)")
    dialog.open()


def open_big_image(title: str, url: str) -> None:
    with ui.dialog() as dialog, ui.card().classes("w-[95vw] max-w-none"):
        with ui.row().classes("w-full items-center"):
            ui.label(title).classes("text-lg")
            ui.space()
            ui.button(icon="close", on_click=dialog.close).props("flat round")
        ui.image(url).props("no-transition loading=eager").classes("w-full")
    dialog.open()


def mosaic_view(run: Run, images: ImageStore, side: str, kind: str) -> None:
    """One stitched board image of the AI PC (kind: original | binary_overlay); click = full size."""
    rel = images.mosaics_rel(run.result_dir or "").get(f"{images.side_suffix(side)}_{kind}")
    if rel is None:
        ui.label("no AI image").classes("text-gray-400 text-sm")
        return
    url = f"{media_url('results', rel)}?v={run.id}"
    title = f"{run.run_code}  -  {SIDE_LABEL.get(side, side)}  -  {VIEWS[kind]}"
    ui.image(url).props("no-transition no-spinner loading=eager").classes("w-full cursor-pointer rounded") \
        .on("click", lambda: open_big_image(title, url))


def grid_cells(images: list[Image], run: Run, flip_rows: bool) -> list[list[tuple[int, int]]]:
    """(row, col) of every tile as shown on the screen, top row first. The whole grid of the run from the start,
    so that tiles do not move while the board is photographed."""
    rows = max([i.row + 1 for i in images] + [run.grid_y or 0])
    cols = max([i.col + 1 for i in images] + [run.grid_x or 0])
    order = reversed(range(rows)) if flip_rows else range(rows)
    return [[(r, c) for c in range(cols)] for r in order]


def image_grid(images: list[Image], run: Run, cam: CameraConfig, with_title: bool = True) -> None:
    """Camera patches of one side laid out by their row/col on the board (labels 1-based like the files).
    cam.view_*: photos are turned, and rows flipped, so that neighbours fit together. Screen only.

    Every tile is TILE_PX x TILE_PX; a big board simply makes the grid larger and the panel scrolls."""
    side = cam.side
    imgs = [i for i in images if i.side == side]
    if with_title:
        ui.label(f"{SIDE_LABEL.get(side, side)}  ({len(imgs)})").classes("text-sm font-bold text-gray-600")
    if not imgs:
        ui.label("no images yet").classes("text-gray-400 text-sm")
        return
    cells = grid_cells(imgs, run, cam.view_flip_rows)
    cols = len(cells[0])
    tile = f"width:{TILE_PX}px;height:{TILE_PX}px"
    with ui.element("div").classes("grid gap-1").style(f"grid-template-columns:repeat({cols},{TILE_PX}px)"):
        by_pos = {(i.row, i.col): i for i in imgs}
        for line in cells:
            for r, c in line:
                img = by_pos.get((r, c))
                if img is None:
                    ui.element("div").classes("bg-gray-100 rounded").style(tile)
                    continue
                border = {"NG": "border-4 border-red-600", "OK": "border-2 border-green-500"}.get(
                    img.result or "", "border border-gray-300")
                with ui.element("div").classes(f"relative cursor-pointer rounded overflow-hidden bg-black {border}") \
                        .style(tile).on("click", lambda _e, im=img: open_image_dialog(im, cam.view_rotate, bool(run.photos_deleted))):
                    ui.image(thumb_url(img)).props("no-transition no-spinner fit=contain").classes("w-full h-full") \
                        .style(f"transform:rotate({cam.view_rotate}deg)")
                    ui.label(f"r{r + 1}c{c + 1}").classes("absolute top-0 left-0 bg-black/60 text-white text-xs px-1")


def status_text(run: Run) -> str:
    """Waiting for the AI PC is part of the run: the operator sees RUNNING until the result is there."""
    return "RUNNING" if run.status == "AI_PENDING" else run.status


def warning_badges(run: Run) -> None:
    """A verdict that must not be used for production says so."""
    if run.simulated or run.mock_ai:
        ui.badge(f"SIMULATED: {run.simulated or 'AI PC'}" + (" - random result" if run.mock_ai else ""), color="orange")
    if run.barcode_mode == "test":
        ui.badge("S/N not sent to the AI PC", color="orange")


def run_summary(run: Run) -> None:
    with ui.row().classes("items-center gap-3"):
        if run.result:
            ui.label(run.result).classes(
                f"text-5xl font-black {'text-green-600' if run.result == 'OK' else 'text-red-600'}")
        elif run.status == "AI_PENDING":
            ui.spinner(size="lg")
            ui.label("AI checking...").classes("text-xl")
        else:
            ui.label(run.status).classes("text-2xl font-bold text-gray-600")
        warning_badges(run)
    rows = [
        ("S/N", run.sn), ("P/N", run.p_no or "-"), ("M_NO", run.m_no), ("Model", run.model or "-"),
        ("PCB", f"{run.pcb_length_mm:g} x {run.pcb_width_mm:g} mm"),
        ("FOV", f"{run.fov_x_mm:g} x {run.fov_y_mm:g} mm"), ("Points", str(run.points_total)),
        ("Inspection ID", run.inspection_id or "-"), ("Grid", f"{run.grid_x} x {run.grid_y}" if run.grid_x else "-"), ("Simulated", run.simulated or ("AI PC" if run.mock_ai else "-")),
        ("Status", status_text(run)), ("Started", run.created_at.strftime("%Y-%m-%d %H:%M:%S")),
    ]
    with ui.grid(columns=2).classes("gap-x-4 gap-y-0 text-sm"):
        for k, v in rows:
            ui.label(k).classes("text-gray-500")
            ui.label(v)
    if run.error:
        ui.label(run.error).classes("text-red-600 text-sm")


def run_summary_bar(run: Run) -> None:
    """Same facts as run_summary, in one horizontal line (Run tab)."""
    with ui.row().classes("items-center gap-6 no-wrap"):
        if run.result:
            ui.label(run.result).classes(
                f"text-4xl font-black {'text-green-600' if run.result == 'OK' else 'text-red-600'}")
        elif run.status == "AI_PENDING":
            ui.spinner(size="md")
            ui.label("AI checking...").classes("text-lg")
        else:
            ui.label(run.status).classes("text-xl font-bold text-gray-600")
        warning_badges(run)
        for k, v in (("S/N", run.sn), ("P/N", run.p_no or "-"),
                     ("PCB", f"{run.pcb_length_mm:g} x {run.pcb_width_mm:g} mm"),
                     ("Points", str(run.points_total)), ("Status", status_text(run)),
                     ("Started", run.created_at.strftime("%H:%M:%S"))):
            with ui.column().classes("gap-0"):
                ui.label(k).classes("text-xs text-gray-500")
                ui.label(v).classes("text-sm font-medium")
        if run.error:
            ui.label(run.error).classes("text-red-600 text-sm")


def register_ui(ctx: Context) -> None:
    wf, store, cfg = ctx.workflow, ctx.store, ctx.cfg

    @ui.page("/")
    def index() -> None:
        ui.colors(primary="#1d4ed8")
        ui.add_body_html(SCAN_JS)
        snap = wf.snapshot()

        # ---------------------------------------------------------- header
        with ui.header().classes("items-center bg-slate-900 py-2"):
            ui.label(cfg.ui.title).classes("text-xl font-bold")
            if cfg.sim:
                ui.badge("SIMULATION", color="orange")
            mode_badge = ui.badge("")
            ui.space()
            state_badge = ui.badge("", color="grey").classes("text-base px-3 py-1")
            plc_chip = ui.chip("PLC", icon="settings_input_component").props("dense")
            cam_chip = ui.chip("Cameras", icon="photo_camera").props("dense")
            ai_chip = ui.chip("AI PC", icon="memory").props("dense")
            with ai_chip:
                ai_tip = ui.tooltip("")

            disk_chip = ui.chip("", icon="storage", color="negative", text_color="white").props("dense")

        with ui.tabs().classes("w-full") as tabs:
            tab_run = ui.tab("Run", icon="play_circle")
            tab_hist = ui.tab("History", icon="history")
            tab_dev = ui.tab("Devices", icon="lan")
            tab_set = ui.tab("Settings", icon="tune")

        def on_tab_change(e) -> None:
            name = e.value if isinstance(e.value, str) else getattr(e.value, "props", {}).get("name")
            if name == "History":
                refresh_history()
            if name != "Settings":
                lock_settings()

        with ui.tab_panels(tabs, value=tab_run, animated=False, on_change=on_tab_change).classes("w-full"):
            # ------------------------------------------------------- RUN
            with ui.tab_panel(tab_run).classes("p-2"):
                # top: board input, one horizontal line
                with ui.card().classes(f"w-full py-2 {SN_AREA}"):
                    with ui.row().classes("w-full items-center gap-3"):
                        sn_input = ui.input("S/N (scan or type, Enter to start)").props(
                            "outlined dense autofocus clearable").classes("w-72 text-lg scan-sn")
                        # simulated shopfloor: the operator types what it would answer
                        m_pn = ui.input("P/N").props("outlined dense").classes("w-40")
                        m_len = ui.number("Length (mm)", min=1, max=1000, format="%.1f").props("outlined dense") \
                            .classes("w-32")
                        m_wid = ui.number("Width (mm)", min=1, max=1000, format="%.1f").props("outlined dense") \
                            .classes("w-32")
                        ui.space()
                        start_btn = ui.button("Start", icon="play_arrow", on_click=lambda: do_start()).classes("w-32")
                        stop_btn = ui.button("Stop", icon="stop", color="negative", on_click=lambda: ask_stop())
                        reset_btn = ui.button("Reset", icon="restart_alt", color="warning",
                                              on_click=lambda: wf.request_reset())
                # status + last board, one horizontal line
                with ui.card().classes("w-full py-2"):
                    with ui.row().classes("w-full items-center gap-6 no-wrap"):
                        with ui.column().classes("w-80 shrink-0 gap-0"):
                            state_label = ui.label("").classes("text-base font-bold")
                            msg_label = ui.label("").classes("text-xs text-gray-600")
                            progress = ui.linear_progress(value=0, show_value=False).props("size=10px")
                            point_label = ui.label("").classes("text-xs")
                            error_label = ui.label("").classes("text-red-600 text-xs")
                        ui.separator().props("vertical")
                        summary_card = ui.row().classes("grow")
                # bottom: F and B side by side, fixed height, each scrolls on its own
                with ui.grid(columns=2).classes("w-full gap-2"):
                    panels = {}
                    for side in ("TOP", "BOTTOM"):
                        with ui.card().classes(f"{IMAGE_AREA} p-2 gap-1"):
                            with ui.row().classes("w-full items-center"):
                                title = ui.label(SIDE_LABEL[side]).classes("text-sm font-bold text-gray-600")
                                ui.space()
                                choice = ui.toggle(VIEWS, value="photos", on_change=lambda: refresh()).props("dense no-caps")
                            choice.set_visibility(False)  # until there is an AI result
                            panels[side] = {"title": title, "view": choice}
                            panels[side]["area"] = ui.scroll_area().classes("w-full grow")

                def ask_stop() -> None:
                    """The AI PC has not finished this board: ask before throwing the inspection away."""
                    if not wf.snapshot().running:
                        return
                    run_id = wf.snapshot().run_id  # None: still at the shopfloor lookup

                    def same_run() -> bool:
                        now = wf.snapshot()
                        return now.running and run_id in (None, now.run_id)

                    def stop_board() -> None:
                        if same_run():  # not the next board, if this one finished meanwhile
                            wf.request_abort()
                        dialog.close()

                    with ui.dialog() as dialog, ui.card():
                        ui.label("Stop this board?").classes("text-lg font-bold")
                        ui.label("The AI PC has not finished yet. This board gets no result and its photos "
                                 "are deleted.")
                        ui.label("This does not stop the motion of the machine: use the HMI or the emergency "
                                 "stop for that.").classes("text-red-700")
                        with ui.row().classes("w-full justify-end"):
                            ui.button("No", on_click=dialog.close).props("flat")
                            ui.button("Yes, stop", color="negative", on_click=stop_board)
                        ui.timer(0.5, lambda: None if same_run() else dialog.close())
                    dialog.open()

                def do_start() -> None:
                    sn = (sn_input.value or "").strip()
                    if problem := sn_error(sn):
                        ui.notify(problem, type="warning")
                        return
                    if wf.snapshot().state != State.IDLE:
                        ui.notify("Not ready for a new board", type="warning")
                        return
                    typed = (m_pn.value or "").strip(), m_len.value, m_wid.value
                    known = not cfg.sim and sn in cfg.shopfloor.simulated_boards  # like the real one: goes before typing
                    if "shopfloor" not in wf.simulated or known or (cfg.sim and not any(typed)):  # --sim: demo boards
                        wf.request_start(StartRequest(sn))
                    elif not all(typed):
                        ui.notify("Simulated shopfloor does not know this S/N: type P/N, length and width first (they stay for the next boards)", type="warning")
                        return
                    else:
                        wf.request_start(StartRequest(sn, float(m_len.value), float(m_wid.value), manual_pn=typed[0]))
                    sn_input.value = ""

                sn_input.on("keydown.enter", do_start)

                def on_scan(e) -> None:
                    """Auto: a scan starts the board. Manual: it only fills in the S/N, the operator presses Start."""
                    sn = str(e.args or "").strip()
                    state = wf.snapshot().state
                    problem = sn_error(sn)
                    if not problem and tabs.value == "Settings":  # do not start the machine or lose the edits
                        problem = f"S/N {sn} not taken: open the Run tab first"
                    if not problem and state != State.IDLE:
                        problem = f"S/N {sn} not taken: " + (
                            "press Reset first" if state == State.ERROR else
                            "PLC or camera is not connected" if state == State.CONNECTING else
                            "the board before is not finished")
                    if problem:
                        sn_input.value = ""
                        store.log(f"Scanner: {problem}", level="WARN", source="SCANNER")
                        ui.notify(problem, type="warning")
                        return
                    tabs.set_value("Run")
                    sn_input.value = sn
                    store.log(f"Scanner: S/N {sn}", source="SCANNER")
                    if ctx.mode == "auto":
                        do_start()
                    else:
                        ui.notify(f"S/N {sn} scanned. Press Start.", type="info")

                def on_keys(e) -> None:
                    """How fast the S/N came in: tells a scanner that is not recognised from a person."""
                    a = e.args
                    log.info("S/N keys: %s, ms between keys %s, Enter after %s, %s",
                             "scan" if a["scan"] else "typed or slow scanner", a["gaps"], a["enter"], a["kinds"])

                ui.on("scan", on_scan)
                ui.on("keys", on_keys)

            # --------------------------------------------------- HISTORY
            with ui.tab_panel(tab_hist):
                with ui.row().classes("items-center"):
                    search = ui.input("Search S/N / M_NO / run").props("outlined dense clearable")
                    ui.button("Search", icon="search", on_click=lambda: refresh_history())
                columns = [
                    {"name": "created", "label": "Time", "field": "created", "sortable": True, "align": "left"},
                    {"name": "sn", "label": "S/N", "field": "sn", "sortable": True, "align": "left"},
                    {"name": "m_no", "label": "M_NO", "field": "m_no", "sortable": True, "align": "left"},
                    {"name": "model", "label": "Model", "field": "model", "align": "left"},
                    {"name": "points", "label": "Points", "field": "points"},
                    {"name": "simulated", "label": "Simulated", "field": "simulated", "sortable": True},
                    {"name": "status", "label": "Status", "field": "status", "sortable": True},
                    {"name": "result", "label": "Result", "field": "result", "sortable": True},
                ]
                table = ui.table(columns=columns, rows=[], row_key="id", pagination=20).classes("w-full")
                table.on("rowClick", lambda e: open_run_dialog(e.args[1]["id"]))

                def refresh_history() -> None:
                    table.rows = [
                        {"id": r.id, "created": r.created_at.strftime("%Y-%m-%d %H:%M:%S"), "sn": r.sn,
                         "m_no": r.m_no, "model": r.model, "points": r.points_total, "status": status_text(r),
                         "result": (r.result or "") + (" (random)" if r.result and r.mock_ai else ""),
                         "simulated": r.simulated or ("AI PC" if r.mock_ai else "")}
                        for r in store.list_runs(limit=500, search=(search.value or "").strip())
                    ]
                    table.update()

                search.on("keydown.enter", refresh_history)

            # --------------------------------------------------- DEVICES
            with ui.tab_panel(tab_dev):
                with ui.row().classes("w-full gap-4 items-start"):
                    with ui.card().classes("w-80"):
                        ui.label("PLC").classes("font-bold")
                        dev_plc_kind = ui.label("")
                        dev_plc = ui.label("")
                    with ui.card().classes("w-80"):
                        ui.label("Cameras").classes("font-bold")
                        for cam in wf.cameras:
                            ui.label(f"{cam.id} - {cam.side}")
                        dev_cam_kind = ui.label("")
                        dev_cam = ui.label("")
                    with ui.card().classes("w-80"):
                        ui.label("AI PC").classes("font-bold")
                        dev_ai_kind = ui.label("").classes("text-xs")
                        dev_ai = ui.label("")
                    with ui.card().classes("w-80"):
                        ui.label("Shopfloor").classes("font-bold")
                        dev_sf_kind = ui.label("").classes("text-xs break-all")
                        sf_label = ui.label("")

                        def ping_shopfloor() -> None:
                            sf_label.text = "reachable" if wf.shopfloor.ping() else "NOT reachable"

                        ui.button("Test", on_click=ping_shopfloor).props("flat dense")
                ui.label("Event log").classes("font-bold mt-4")
                log_view = ui.log(max_lines=300).classes("w-full h-80 text-xs")
                shown_events: list[str] = []

            # -------------------------------------------------- SETTINGS
            with ui.tab_panel(tab_set):
                unlocked = {"until": 0.0}  # per open page

                def is_unlocked() -> bool:
                    return time.monotonic() < unlocked["until"]

                def touch() -> None:
                    if is_unlocked():
                        unlocked["until"] = time.monotonic() + ADMIN_IDLE_SEC

                def show_saved() -> None:
                    """Fields = what is stored (also throws away edits that were not saved)."""
                    fov.value = store.get_float(SETTING_FOV_X, cfg.default_fov_x_mm)
                    mode.value = ctx.mode
                    for part, switch in sim_switches.items():
                        switch.value = part in wf.simulated
                    ai_wait.value = wf.ai_result_timeout
                    log_days.value = store.get_float(SETTING_LOG_DAYS, DEFAULT_KEEP_DAYS)
                    photo_format.value = ctx.images.image_format

                def lock_settings() -> None:
                    if unlocked["until"]:
                        unlocked["until"] = 0.0
                        show_saved()

                def unlock() -> None:
                    show_saved()
                    unlocked["until"] = time.monotonic() + ADMIN_IDLE_SEC

                def ask_password() -> None:
                    """Unlock; the first time (or after a reset) choose the password."""
                    if not ctx.admin.is_set():
                        choose_password("Choose the admin password")
                        return
                    with ui.dialog() as dialog, ui.card().classes("w-80"):
                        ui.label("Admin password").classes("text-lg font-bold")
                        pw = ui.input("Password", password=True).props("autofocus").classes("w-full")

                        def check() -> None:
                            if ctx.admin.check(pw.value or ""):
                                dialog.close()
                                unlock()
                                return
                            pw.value = ""
                            store.log("Settings: wrong admin password", level="WARN", source="SETTINGS")
                            wait = ctx.admin.wait_sec()
                            ui.notify(f"Too many wrong passwords: wait {wait:.0f} s" if wait else "Wrong password",
                                      type="negative")

                        pw.on("keydown.enter", check)
                        with ui.row().classes("w-full justify-end"):
                            ui.button("Cancel", on_click=dialog.close).props("flat")
                            ui.button("OK", on_click=check)
                    dialog.open()

                def choose_password(title: str) -> None:
                    first = not ctx.admin.is_set()
                    with ui.dialog() as dialog, ui.card().classes("w-80"):
                        ui.label(title).classes("text-lg font-bold")
                        pw1 = ui.input("New password", password=True).props("autofocus").classes("w-full")
                        pw2 = ui.input("Repeat", password=True).classes("w-full")

                        def store_password() -> None:
                            # set meanwhile on another screen, or locked again: not allowed any more
                            if ctx.admin.is_set() if first else not is_unlocked():
                                dialog.close()
                                ui.notify("Not changed: unlock again", type="warning")
                            elif len(pw1.value or "") < MIN_LENGTH:
                                ui.notify(f"At least {MIN_LENGTH} characters", type="warning")
                            elif pw1.value != pw2.value:
                                ui.notify("The two passwords differ", type="warning")
                            else:
                                ctx.admin.set_password(pw1.value)
                                store.log("Settings: admin password changed", source="SETTINGS")
                                dialog.close()
                                ui.notify("Password saved", type="positive")
                                unlock()

                        pw2.on("keydown.enter", store_password)
                        with ui.row().classes("w-full justify-end"):
                            ui.button("Cancel", on_click=dialog.close).props("flat")
                            ui.button("OK", on_click=store_password)
                    dialog.open()

                def save_settings() -> None:
                    if not is_unlocked():
                        ui.notify("Unlock the settings first", type="warning")
                        return
                    if not fov.value or fov.value < 1 or fov.value != int(fov.value):
                        ui.notify("FOV must be a whole number of mm", type="warning")
                        return
                    if not ai_wait.value or ai_wait.value < 10:
                        ui.notify("AI wait time: at least 10 s", type="warning")
                        return
                    if not log_days.value or not 1 <= log_days.value <= 3650 or log_days.value != int(log_days.value):
                        ui.notify("Log files: a whole number of days, 1 to 3650", type="warning")
                        return
                    old = {SETTING_FOV_X: store.get_float(SETTING_FOV_X, cfg.default_fov_x_mm),
                           SETTING_FOV_Y: store.get_float(SETTING_FOV_Y, cfg.default_fov_y_mm),
                           SETTING_AI_TIMEOUT: wf.ai_result_timeout,
                           SETTING_LOG_DAYS: store.get_float(SETTING_LOG_DAYS, DEFAULT_KEEP_DAYS),
                           SETTING_IMAGE_FORMAT: ctx.images.image_format}
                    new = {SETTING_FOV_X: float(fov.value), SETTING_FOV_Y: float(fov.value),
                           SETTING_AI_TIMEOUT: float(ai_wait.value),
                           SETTING_LOG_DAYS: float(log_days.value),
                           SETTING_IMAGE_FORMAT: photo_format.value}
                    chosen = frozenset(part for part, switch in sim_switches.items() if switch.value)
                    sims_before, plc_fov = wf.simulated, wf.snapshot().plc_fov
                    before = f"{ctx.mode} [{names(wf.simulated)}]"
                    if not ctx.set_mode(mode.value, chosen):  # refused while a board is running
                        ui.notify("Cannot change settings while a board is running", type="warning")
                        return
                    for key, value in new.items():
                        store.set_setting(key, value)
                        if old[key] != value:
                            store.log(f"Settings: {key} {old[key]} -> {value}", source="SETTINGS")
                    ctx.logs.set_keep_days(new[SETTING_LOG_DAYS])
                    ctx.images.set_format(new[SETTING_IMAGE_FORMAT])
                    sims_after = allowed(ctx.mode, chosen)
                    after = f"{ctx.mode} [{names(sims_after)}]"
                    if after != before:
                        store.log(f"Settings: mode {before} -> {after}", source="SETTINGS")
                    if ctx.mode == "auto":
                        for part, switch in sim_switches.items():
                            switch.value = part in sims_after
                    fov_changed = old[SETTING_FOV_X] != new[SETTING_FOV_X]
                    if fov_goes_to_plc(sims_before, sims_after, fov_changed, plc_fov):
                        wf.request_send_fov()
                    touch()
                    ui.notify("Settings saved", type="positive")

                with ui.row().classes("items-center gap-3"):
                    unlock_btn = ui.button("Unlock", icon="lock", on_click=ask_password)
                    lock_btn = ui.button("Lock", icon="lock_open", color="positive", on_click=lock_settings)
                    pw_btn = ui.button("Change password", on_click=lambda: choose_password("New admin password")) \
                        .props("flat")
                    lock_label = ui.label("Locked while a board is running").classes("text-orange-600 font-bold")
                with ui.card().classes("w-[36rem] mt-2"):
                    ui.label("Mode").classes("font-bold")
                    mode = ui.toggle({"auto": "Auto", "manual": "Manual"}, on_change=touch).props("no-caps")
                    ui.label("Auto: a scan starts the board. PLC, cameras and AI PC are real.").classes("text-xs text-gray-500") \
                        .bind_visibility_from(mode, "value", value="auto")
                    with ui.column().classes("gap-0"):
                        ui.label("Manual: for trying things out. Choose what is simulated; the rest is real.") \
                            .classes("text-xs text-gray-500").bind_visibility_from(mode, "value", value="manual")
                        sim_switches = {
                            part: ui.switch(text, on_change=touch).props("color=orange") for part, text in {
                                "ai": "Simulate AI PC (random OK / NG)",
                                "shopfloor": "Simulate shopfloor (type P/N and board size in Run)",
                                "plc": "Simulate PLC (the machine does not move)",
                                "camera": "Simulate camera (fake photos)"}.items()}
                        for part, switch in sim_switches.items():
                            if part not in AUTO_PARTS:
                                switch.bind_visibility_from(mode, "value", value="manual")
                        fake_note = ui.label("Fake photos then go to the real AI PC and stay in its photo folder.") \
                            .classes("text-xs text-orange-600")
                    ui.label("Field of view").classes("font-bold mt-2")
                    fov = ui.number("FOV (mm), X and Y", min=1, max=500, step=1, format="%.0f",
                                    on_change=touch).classes("w-60")
                    fov_plc = ui.label("").classes("text-xs")
                    ui.label("AI PC").classes("font-bold mt-2")
                    ai_wait = ui.number("Max wait for the AI result (s)", min=10, max=3600, step=10, format="%.0f",
                                        on_change=touch).classes("w-60")
                    ui.label("Camera photos").classes("font-bold mt-2")
                    photo_format = ui.toggle({f: f.upper() for f in IMAGE_FORMATS}, on_change=touch).props("no-caps")
                    ui.label("Same picture and same size (61 MB). BMP is saved faster. Used from the next board on.") \
                        .classes("text-xs text-gray-500")
                    ui.label("Log files").classes("font-bold mt-2")
                    log_days = ui.number("Delete log files after (days)", min=1, max=3650, step=1, format="%.0f",
                                         on_change=touch).classes("w-60")
                    save_btn = ui.button("Save", icon="save", on_click=save_settings)
                    show_saved()
                with ui.card().classes("w-[36rem] mt-4"):
                    ui.label("Machine configuration (config.yaml, restart to apply)").classes("font-bold")
                    for k, v in [
                        ("Machine", cfg.machine_id), ("Data folder", str(cfg.data_dir)),
                        ("PLC", f"{cfg.plc.host}:{cfg.plc.port}"),
                        ("Shopfloor", cfg.shopfloor.url),
                        ("AI PC", cfg.ai.base_url), ("Images folder", str(cfg.images_dir)),
                        ("AI results folder", str(cfg.results_dir)),
                        ("Original photos", "never deleted" if cfg.keep_photos_boards is None else f"kept for the newest {cfg.keep_photos_boards} boards"),
                        ("Log files", str(ctx.logs.folder)),
                        ("Simulated AI folders", f"{ctx.images.mock_images_dir.name}, {ctx.images.mock_results_dir.name}"
                         f"  (in {ctx.images.mock_results_dir.parent})"),
                        ("Web / API port", str(cfg.ui.port)),
                    ]:
                        with ui.row().classes("gap-2 text-sm"):
                            ui.label(f"{k}:").classes("text-gray-500 w-36")
                            ui.label(v).classes("break-all")

        # ------------------------------------------------------ run view
        view = {"run_id": None, "key": None}
        cams = {side: next((c for c in cfg.cameras if c.side == side), CameraConfig("", side)) for side in SIDE_LABEL}

        def open_run_dialog(run_id: int) -> None:
            run = store.get_run(run_id)
            if run is None:
                return
            imgs = store.current_images(run_id)
            with ui.dialog() as dialog, ui.card().classes("w-[95vw] max-w-none"):
                with ui.row().classes("w-full"):
                    ui.label(run.run_code).classes("text-lg font-bold")
                    ui.space()
                    ui.button(icon="close", on_click=dialog.close).props("flat round")
                with ui.row().classes("w-full no-wrap items-start gap-4"):
                    with ui.column().classes("w-80 shrink-0"):
                        run_summary(run)
                    with ui.column().classes("grow"):
                        if run.result_dir:
                            for kind in ("binary_overlay", "original"):
                                ui.label(VIEWS[kind]).classes("text-sm font-bold text-gray-600")
                                with ui.grid(columns=2).classes("w-full gap-2"):
                                    for side in ("TOP", "BOTTOM"):
                                        with ui.column().classes("gap-0"):
                                            ui.label(SIDE_LABEL[side]).classes("text-xs text-gray-500")
                                            mosaic_view(run, ctx.images, side, kind)
                        if len(imgs) < store.count_images(run_id):
                            ui.label("This board was inspected again: its camera photos were replaced.") \
                                .classes("text-orange-600 text-sm")
                        else:
                            for side in ("TOP", "BOTTOM"):
                                image_grid(imgs, run, cams[side])
            dialog.open()

        def refresh() -> None:
            s = wf.snapshot()
            # one word for the operator; the exact step is in the line below the S/N box
            state_badge.text = "RUNNING" if s.running else s.state.value
            state_badge.props(f"color={'primary' if s.running else STATE_COLOR.get(s.state, 'grey')}")
            sims = s.simulated
            off = [side for side, ok in s.cameras.items() if not ok]
            cam_text = f"Camera {' + '.join(off)}" if off else "Cameras"   # names the one that is missing
            for chip, part, text, ok in ((plc_chip, "plc", "PLC", s.plc_connected),
                                         (cam_chip, "camera", cam_text, s.cameras_ready),
                                         (ai_chip, "ai", "AI PC", s.ai_online)):
                color = "negative" if not ok and part != "ai" else "orange" if part in sims else \
                    "positive" if ok else "negative"
                chip.props(f"color={color} text-color=white")
                chip.text = f"{text} (SIM)" if part in sims else text
            mode_badge.text = ctx.mode.upper() + (
                f" - simulated: {names(sims)}" if sims else "" if ctx.mode == "auto" else " - all devices real")
            mode_badge.props(f"color={'orange' if sims else 'positive' if ctx.mode == 'auto' else 'grey'}")
            for field in (m_pn, m_len, m_wid):
                field.set_visibility("shopfloor" in sims)
            fake_note.set_visibility(bool(mode.value == "manual" and sim_switches["camera"].value and not sim_switches["ai"].value))
            ai_tip.text = s.ai_text

            free_gb = shutil.disk_usage(cfg.images_dir).free / 1e9
            disk_chip.text = f"Disk: {free_gb:.0f} GB free"
            disk_chip.set_visibility(free_gb < cfg.min_free_gb)

            # settings: admin only, and never from S/N entry until the AI result
            if unlocked["until"] and not is_unlocked():
                lock_settings()
            admin = is_unlocked()
            for control in (fov, ai_wait, photo_format, log_days, save_btn):
                control.set_enabled(admin and not s.running)
            mode.set_enabled(admin and not s.running and not ctx.fixed_mode)
            for part, switch in sim_switches.items():
                switch.set_enabled(admin and not s.running and (not ctx.fixed_mode or part == "ai"))
            unlock_btn.set_visibility(not admin)
            lock_btn.set_visibility(admin)
            pw_btn.set_visibility(admin)
            lock_label.set_visibility(s.running)
            saved_fov = store.get_float(SETTING_FOV_X, cfg.default_fov_x_mm)
            same = s.plc_fov == saved_fov
            fov_plc.text = "PLC: not read yet" if s.plc_fov is None else \
                f"PLC has {s.plc_fov:g} mm" + ("" if same else f", saved here: {saved_fov:g} mm. Save sends it to the PLC.")
            fov_plc.classes(replace="text-xs " + ("text-gray-500" if same else "text-orange-600 font-bold"))

            state_label.text = f"RUNNING - {s.state_text}" if s.running else s.state_text
            msg_label.text = s.message
            progress.value = (s.points_done / s.points_total) if (s.run_id and s.points_total) else 0
            point_label.text = (f"Point {s.points_done}/{s.points_total}"
                                + (f"  (r{s.current_point[0] + 1}c{s.current_point[1] + 1})" if s.current_point else "")
                                ) if s.run_id else ""
            error_label.text = s.error
            idle = s.state == State.IDLE
            start_btn.set_enabled(idle)
            stop_btn.set_enabled(s.running)  # from Start until the AI result is there
            stop_btn.props(f"color={'negative' if s.running else 'grey'}")
            reset_btn.set_visibility(s.state == State.ERROR)

            # devices tab
            link = wf.plc_link_status
            link_txt = {1: "link OK", 2: "LINK TIMEOUT (heartbeat)"}.get(link, f"link {link}") \
                if (link is not None and s.plc_connected) else ""
            dev_plc.text = f"{'CONNECTED' if s.plc_connected else 'DISCONNECTED'} - {s.state.value}" \
                + (f" - D1800: {link_txt}" if link_txt else "")
            dev_cam.text = ", ".join(f"{side}: {'ready' if ok else 'NOT ready'}" for side, ok in s.cameras.items())
            dev_ai.text = f"{'online' if s.ai_online else 'OFFLINE'} - {s.ai_text}"
            dev_plc_kind.text = "Simulated" if "plc" in sims else f"{cfg.plc.host}:{cfg.plc.port} (SLMP 3E)"
            dev_cam_kind.text = "Simulated" if "camera" in sims else "Real cameras"
            dev_ai_kind.text = "Simulated" if "ai" in sims else cfg.ai.base_url
            dev_sf_kind.text = "Simulated" if "shopfloor" in sims else (cfg.shopfloor.url or "not configured")
            new = [e for e in s.events if e not in shown_events]
            for e in new:
                log_view.push(e)
                shown_events.append(e)
            del shown_events[:-200]

            # run view: current run, else the last one
            run_id = s.run_id or s.last_run_id or (store.list_runs(limit=1)[0].id if store.list_runs(limit=1) else None)
            if run_id is None:
                return
            run = store.get_run(run_id)
            if run is None:
                return
            n_images = store.count_images(run_id)
            views = tuple(p["view"].value for p in panels.values())
            key = (run_id, n_images, run.status, run.result, run.photos_deleted, views)
            if key == view["key"]:
                return
            view["key"] = key
            summary_card.clear()
            with summary_card:
                run_summary_bar(run)
            imgs = store.current_images(run_id)
            for side, panel in panels.items():
                n = sum(1 for i in imgs if i.side == side)
                panel["title"].text = f"{SIDE_LABEL[side]}  ({n})"
                panel["view"].set_visibility(bool(run.result_dir))
                kind = panel["view"].value if run.result_dir else "photos"
                panel["area"].clear()
                with panel["area"]:
                    if kind == "photos":
                        image_grid(imgs, run, cams[side], with_title=False)
                    else:
                        mosaic_view(run, ctx.images, side, kind)

        ui.timer(0.3, refresh)
        # keep the S/N box focused for barcode scanners
        sn_input.run_method("focus")
