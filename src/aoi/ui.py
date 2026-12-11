"""Operator UI (NiceGUI). One page, four tabs: Run, History, Devices, Settings.

The UI only reads `workflow.snapshot()` and the database, and sends commands
to the workflow. It never talks to the PLC or cameras directly.
"""

from __future__ import annotations

import time
from typing import Optional

from nicegui import ui

from .app import Context
from .core.workflow import SETTING_FOV_X, SETTING_FOV_Y, StartRequest, State
from .db import Image, Run
from .storage import ImageStore

RESULT_COLOR = {"OK": "positive", "NG": "negative"}
STATE_COLOR = {
    State.IDLE: "positive", State.ERROR: "negative", State.CONNECTING: "warning",
    State.CAPTURING: "primary", State.WAIT_PLC: "primary", State.SENDING: "primary",
    State.LOOKUP: "primary", State.FINISHING: "primary", State.STOPPED: "grey",
}


def thumb_url(img: Image) -> str:
    return f"/media/thumbs/{img.thumb_rel_path or img.rel_path}"


def image_url(img: Image) -> str:
    return f"/media/images/{img.rel_path}"


def defects_svg(img: Image) -> str:
    parts = []
    for d in img.defects:
        bbox = d.get("bbox") or []
        if len(bbox) != 4:
            continue
        x, y, w, h = bbox
        label = f"{d.get('type', 'defect')} {float(d.get('score', 0)):.2f}"
        parts.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="none" stroke="#ff1744" stroke-width="6"/>'
            f'<text x="{x}" y="{max(0, y - 10)}" fill="#ff1744" font-size="36" font-weight="bold">{label}</text>'
        )
    return "".join(parts)


SIDE_LABEL = {"TOP": "F - front", "BOTTOM": "B - back"}
TILE_PX = 180          # every camera thumbnail is shown at TILE_PX x TILE_PX (images are square, 4504 x 4504)
IMAGE_AREA = "h-[calc(100vh-330px)] min-h-[360px]"   # fixed-height F / B panels; they scroll inside


def open_image_dialog(img: Image) -> None:
    """One camera patch, with the AI's boxes (if result.json named this patch)."""
    with ui.dialog() as dialog, ui.card().classes("w-[90vw] max-w-none"):
        with ui.row().classes("w-full items-center"):
            ui.label(f"{SIDE_LABEL.get(img.side, img.side)}  r{img.row + 1}c{img.col + 1}  -  "
                     f"{img.rel_path.split('/')[-1]}").classes("text-lg")
            if img.result:
                ui.badge(img.result, color=RESULT_COLOR.get(img.result, "grey")).classes("text-base")
            ui.space()
            ui.button("Download", icon="download",
                      on_click=lambda: ui.navigate.to(f"/api/images/{img.id}/file", new_tab=True)).props("flat")
            ui.button(icon="close", on_click=dialog.close).props("flat round")
        ui.interactive_image(image_url(img), content=defects_svg(img)).classes("w-full")
        for d in img.defects:
            ui.label(f"- {d.get('type')}  score {d.get('score')}  bbox {d.get('bbox')}").classes("text-sm")
    dialog.open()


def open_big_image(title: str, url: str) -> None:
    with ui.dialog() as dialog, ui.card().classes("w-[95vw] max-w-none"):
        with ui.row().classes("w-full items-center"):
            ui.label(title).classes("text-lg")
            ui.space()
            ui.button(icon="close", on_click=dialog.close).props("flat round")
        ui.image(url).props("no-transition").classes("w-full")
    dialog.open()


def ai_result_panel(run: Run, images: ImageStore) -> None:  # unused for now (decided 2026-12-11)
    """The stitched / detected board images the AI PC wrote into {P/N}_{S/N}_RESULT."""
    files = images.result_files_rel(run.folder, images.board_base(run.p_no, run.sn))
    found = {k: rel for k, rel in files.items() if images.abs_image(rel).is_file()}
    if not any(k.endswith(("_detected", "_stitched")) for k in found):
        return
    with ui.row().classes("w-full items-center"):
        ui.label("AI result").classes("text-sm font-bold text-gray-600")
        view = ui.toggle({"detected": "Detected", "stitched": "Stitched original"}, value="detected").props("dense")
        ui.space()
        if "json" in found:
            ui.link("result.json", f"/api/runs/{run.id}/result/json", new_tab=True).classes("text-sm")
    with ui.grid(columns=2).classes("w-full gap-2"):
        for side, label in (("F", "F - front"), ("B", "B - back")):
            with ui.column().classes("gap-0"):
                ui.label(label).classes("text-xs text-gray-500")
                for kind in ("detected", "stitched"):
                    rel = found.get(f"{side}_{kind}")
                    if rel is None:
                        continue
                    url = f"/media/images/{rel}?v={int(images.abs_image(rel).stat().st_mtime)}"
                    ui.image(url).props("no-transition no-spinner").classes("w-full cursor-pointer rounded") \
                        .on("click", lambda _e, u=url, t=f"{label} - {kind}": open_big_image(t, u)) \
                        .bind_visibility_from(view, "value", value=kind)


def image_grid(images: list[Image], side: str, with_title: bool = True) -> None:
    """Camera patches of one side laid out by their row/col on the board (labels 1-based like the files).

    Every tile is TILE_PX x TILE_PX; a big board simply makes the grid larger and the panel scrolls."""
    imgs = [i for i in images if i.side == side]
    if with_title:
        ui.label(f"{SIDE_LABEL.get(side, side)}  ({len(imgs)})").classes("text-sm font-bold text-gray-600")
    if not imgs:
        ui.label("no images yet").classes("text-gray-400 text-sm")
        return
    cols = max(i.col for i in imgs) + 1
    tile = f"width:{TILE_PX}px;height:{TILE_PX}px"
    with ui.element("div").classes("grid gap-1").style(f"grid-template-columns:repeat({cols},{TILE_PX}px)"):
        by_pos = {(i.row, i.col): i for i in imgs}
        for r in range(max(i.row for i in imgs) + 1):
            for c in range(cols):
                img = by_pos.get((r, c))
                if img is None:
                    ui.element("div").classes("bg-gray-100 rounded").style(tile)
                    continue
                border = {"NG": "border-4 border-red-600", "OK": "border-2 border-green-500"}.get(
                    img.result or "", "border border-gray-300")
                with ui.element("div").classes(f"relative cursor-pointer rounded overflow-hidden bg-black {border}") \
                        .style(tile).on("click", lambda _e, im=img: open_image_dialog(im)):
                    ui.image(thumb_url(img)).props("no-transition no-spinner fit=contain").classes("w-full h-full")
                    ui.label(f"r{r + 1}c{c + 1}").classes("absolute top-0 left-0 bg-black/60 text-white text-xs px-1")


def run_summary(run: Run, ai_status: Optional[str]) -> None:
    with ui.row().classes("items-center gap-3"):
        if run.result:
            ui.label(run.result).classes(
                f"text-5xl font-black {'text-green-600' if run.result == 'OK' else 'text-red-600'}")
        elif run.status == "AI_PENDING":
            ui.spinner(size="lg")
            ui.label("AI checking..." if ai_status == "IN_PROGRESS" else "Waiting for AI PC").classes("text-xl")
        else:
            ui.label(run.status).classes("text-2xl font-bold text-gray-600")
    rows = [
        ("S/N", run.sn), ("P/N", run.p_no or "-"), ("M_NO", run.m_no), ("Model", run.model or "-"),
        ("PCB", f"{run.pcb_length_mm:g} x {run.pcb_width_mm:g} mm"),
        ("FOV", f"{run.fov_x_mm:g} x {run.fov_y_mm:g} mm"), ("Points", str(run.points_total)),
        ("Status", run.status), ("Started", run.created_at.strftime("%Y-%m-%d %H:%M:%S")),
    ]
    with ui.grid(columns=2).classes("gap-x-4 gap-y-0 text-sm"):
        for k, v in rows:
            ui.label(k).classes("text-gray-500")
            ui.label(v)
    if run.error:
        ui.label(run.error).classes("text-red-600 text-sm")


def run_summary_bar(run: Run, ai_status: Optional[str]) -> None:
    """Same facts as run_summary, in one horizontal line (Run tab)."""
    with ui.row().classes("items-center gap-6 no-wrap"):
        if run.result:
            ui.label(run.result).classes(
                f"text-4xl font-black {'text-green-600' if run.result == 'OK' else 'text-red-600'}")
        elif run.status == "AI_PENDING":
            ui.spinner(size="md")
            ui.label("AI checking..." if ai_status == "IN_PROGRESS" else "Waiting for AI PC").classes("text-lg")
        else:
            ui.label(run.status).classes("text-xl font-bold text-gray-600")
        for k, v in (("S/N", run.sn), ("P/N", run.p_no or "-"),
                     ("PCB", f"{run.pcb_length_mm:g} x {run.pcb_width_mm:g} mm"),
                     ("Points", str(run.points_total)), ("Status", run.status),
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
        snap = wf.snapshot()

        # ---------------------------------------------------------- header
        with ui.header().classes("items-center bg-slate-900 py-2"):
            ui.label(cfg.ui.title).classes("text-xl font-bold")
            if cfg.sim:
                ui.badge("SIMULATION", color="orange")
            ui.space()
            state_badge = ui.badge("", color="grey").classes("text-base px-3 py-1")
            plc_chip = ui.chip("PLC", icon="settings_input_component").props("dense")
            cam_chip = ui.chip("Cameras", icon="photo_camera").props("dense")
            ai_chip = ui.chip("AI PC", icon="memory").props("dense")
            # No AI PC on the network yet: let the built-in fake AI PC answer the jobs (random defects).
            mock_ai = ui.switch("Mock AI PC", value=bool(ctx.sim_ai and ctx.sim_ai.running),
                                on_change=lambda e: ctx.set_mock_ai(e.value)) \
                .props("dark dense color=orange").tooltip(
                    "Fake AI PC inside this app: takes the AI jobs and writes FAKE results "
                    "(random defects, model 'sim'). Switch off when the real AI PC is connected.")

        with ui.tabs().classes("w-full") as tabs:
            tab_run = ui.tab("Run", icon="play_circle")
            tab_hist = ui.tab("History", icon="history")
            tab_dev = ui.tab("Devices", icon="lan")
            tab_set = ui.tab("Settings", icon="tune")

        def on_tab_change(e) -> None:
            name = e.value if isinstance(e.value, str) else getattr(e.value, "props", {}).get("name")
            if name == "History":
                refresh_history()

        with ui.tab_panels(tabs, value=tab_run, animated=False, on_change=on_tab_change).classes("w-full"):
            # ------------------------------------------------------- RUN
            with ui.tab_panel(tab_run).classes("p-2"):
                # top: board input, one horizontal line
                with ui.card().classes("w-full py-2"):
                    with ui.row().classes("w-full items-center gap-3"):
                        sn_input = ui.input("S/N (scan or type, Enter to start)").props(
                            "outlined dense autofocus clearable").classes("w-72 text-lg")
                        manual = ui.switch("Manual mode")
                        m_pn = ui.input("P/N").props("outlined dense").classes("w-40") \
                            .bind_visibility_from(manual, "value")
                        m_len = ui.number("Length (mm)", min=1, max=1000, format="%.1f").props("outlined dense") \
                            .classes("w-32").bind_visibility_from(manual, "value")
                        m_wid = ui.number("Width (mm)", min=1, max=1000, format="%.1f").props("outlined dense") \
                            .classes("w-32").bind_visibility_from(manual, "value")
                        ui.space()
                        start_btn = ui.button("Start", icon="play_arrow", on_click=lambda: do_start()).classes("w-32")
                        abort_btn = ui.button("Abort", icon="stop", color="negative", on_click=lambda: wf.request_abort())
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
                            panels[side] = {"title": ui.label(SIDE_LABEL[side]).classes("text-sm font-bold text-gray-600")}
                            panels[side]["area"] = ui.scroll_area().classes("w-full grow")

                def do_start() -> None:
                    sn = (sn_input.value or "").strip()
                    if not sn:
                        ui.notify("Enter the S/N first", type="warning")
                        return
                    if manual.value:
                        if not m_len.value or not m_wid.value:
                            ui.notify("Manual mode: enter PCB length and width", type="warning")
                            return
                        wf.request_start(StartRequest(sn, float(m_len.value), float(m_wid.value),
                                                      manual_pn=(m_pn.value or "").strip()))
                    else:
                        wf.request_start(StartRequest(sn))
                    sn_input.value = ""

                sn_input.on("keydown.enter", do_start)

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
                    {"name": "status", "label": "Status", "field": "status", "sortable": True},
                    {"name": "result", "label": "Result", "field": "result", "sortable": True},
                ]
                table = ui.table(columns=columns, rows=[], row_key="id", pagination=20).classes("w-full")
                table.on("rowClick", lambda e: open_run_dialog(e.args[1]["id"]))

                def refresh_history() -> None:
                    table.rows = [
                        {"id": r.id, "created": r.created_at.strftime("%Y-%m-%d %H:%M:%S"), "sn": r.sn,
                         "m_no": r.m_no, "model": r.model, "points": r.points_total, "status": r.status,
                         "result": r.result or ""}
                        for r in store.list_runs(limit=500, search=(search.value or "").strip())
                    ]
                    table.update()

                search.on("keydown.enter", refresh_history)

            # --------------------------------------------------- DEVICES
            with ui.tab_panel(tab_dev):
                with ui.row().classes("w-full gap-4 items-start"):
                    with ui.card().classes("w-80"):
                        ui.label("PLC").classes("font-bold")
                        ui.label("Simulated" if cfg.sim else f"{cfg.plc.host}:{cfg.plc.port} (SLMP 3E)")
                        dev_plc = ui.label("")
                    with ui.card().classes("w-80"):
                        ui.label("Cameras").classes("font-bold")
                        for cam in wf.cameras:
                            ui.label(f"{cam.id} - {cam.side} ({'sim' if cfg.sim else 'real'})")
                        dev_cam = ui.label("")
                    with ui.card().classes("w-80"):
                        ui.label("AI PC").classes("font-bold")
                        ui.label(f"Job API: http://<this-pc>:{cfg.ui.port}/api/ai/jobs/next").classes("text-xs")
                        dev_ai = ui.label("")
                        dev_queue = ui.label("")
                    with ui.card().classes("w-80"):
                        ui.label("Shopfloor").classes("font-bold")
                        ui.label("Simulated" if cfg.sim else (cfg.shopfloor.url or "not configured")) \
                            .classes("text-xs break-all")
                        sf_label = ui.label("")

                        def ping_shopfloor() -> None:
                            sf_label.text = "reachable" if wf.shopfloor.ping() else "NOT reachable"

                        ui.button("Test", on_click=ping_shopfloor).props("flat dense")
                ui.label("Event log").classes("font-bold mt-4")
                log_view = ui.log(max_lines=300).classes("w-full h-80 text-xs")
                shown_events: list[str] = []

            # -------------------------------------------------- SETTINGS
            with ui.tab_panel(tab_set):
                with ui.card().classes("w-96"):
                    ui.label("Field of view (sent to the PLC with each job)").classes("font-bold")
                    fov_x = ui.number("FOV X (mm)", value=store.get_float(SETTING_FOV_X, cfg.default_fov_x_mm),
                                      min=1, max=500, format="%.2f").classes("w-full")
                    fov_y = ui.number("FOV Y (mm)", value=store.get_float(SETTING_FOV_Y, cfg.default_fov_y_mm),
                                      min=1, max=500, format="%.2f").classes("w-full")

                    def save_fov() -> None:
                        if wf.snapshot().run_id is not None:
                            ui.notify("Cannot change FOV during a run", type="warning")
                            return
                        if not fov_x.value or not fov_y.value or fov_x.value <= 0 or fov_y.value <= 0:
                            ui.notify("FOV must be > 0", type="warning")
                            return
                        store.set_setting(SETTING_FOV_X, float(fov_x.value))
                        store.set_setting(SETTING_FOV_Y, float(fov_y.value))
                        store.log(f"FOV changed to {fov_x.value} x {fov_y.value} mm", source="SETTINGS")
                        ui.notify("FOV saved", type="positive")

                    ui.button("Save", icon="save", on_click=save_fov)
                with ui.card().classes("w-[36rem] mt-4"):
                    ui.label("Machine configuration (config.yaml, restart to apply)").classes("font-bold")
                    for k, v in [
                        ("Machine", cfg.machine_id), ("Data folder", str(cfg.data_dir)),
                        ("PLC", "simulated" if cfg.sim else f"{cfg.plc.host}:{cfg.plc.port}"),
                        ("Shopfloor", "simulated" if cfg.sim else cfg.shopfloor.url),
                        ("AI shared folder", cfg.ai.shared_images_root or "-"),
                        ("Web / API port", str(cfg.ui.port)),
                    ]:
                        with ui.row().classes("gap-2 text-sm"):
                            ui.label(f"{k}:").classes("text-gray-500 w-36")
                            ui.label(v).classes("break-all")

        # ------------------------------------------------------ run view
        view = {"run_id": None, "key": None}

        def open_run_dialog(run_id: int) -> None:
            run = store.get_run(run_id)
            if run is None:
                return
            job = store.get_ai_job_for_run(run_id)
            imgs = store.list_images(run_id)
            with ui.dialog() as dialog, ui.card().classes("w-[95vw] max-w-none"):
                with ui.row().classes("w-full"):
                    ui.label(run.run_code).classes("text-lg font-bold")
                    ui.space()
                    ui.button(icon="close", on_click=dialog.close).props("flat round")
                with ui.row().classes("w-full no-wrap items-start gap-4"):
                    with ui.column().classes("w-80 shrink-0"):
                        run_summary(run, job.status if job else None)
                    with ui.column().classes("grow"):
                        pass  # AI result images (stitched/detected) not shown for now - see ai_result_panel()
                        image_grid(imgs, "TOP")
                        image_grid(imgs, "BOTTOM")
            dialog.open()

        def refresh() -> None:
            s = wf.snapshot()
            state_badge.text = s.state.value
            state_badge.props(f"color={STATE_COLOR.get(s.state, 'grey')}")
            plc_chip.props(f"color={'positive' if s.plc_connected else 'negative'} text-color=white")
            cam_chip.props(f"color={'positive' if s.cameras_ready else 'negative'} text-color=white")
            ai_chip.props(f"color={'positive' if ctx.presence.online() else 'grey'} text-color=white")
            mock_on = bool(ctx.sim_ai and ctx.sim_ai.running)
            if mock_ai.value != mock_on:  # switched in another browser tab
                mock_ai.set_value(mock_on)
            ai_chip.text = "AI PC (MOCK)" if mock_on else "AI PC"

            state_label.text = s.state_text
            msg_label.text = s.message
            progress.value = (s.points_done / s.points_total) if (s.run_id and s.points_total) else 0
            point_label.text = (f"Point {s.points_done}/{s.points_total}"
                                + (f"  (r{s.current_point[0] + 1}c{s.current_point[1] + 1})" if s.current_point else "")
                                ) if s.run_id else ""
            error_label.text = s.error
            idle = s.state == State.IDLE
            start_btn.set_enabled(idle)
            queue = store.ai_queue_counts()
            waiting_ai = queue.get("PENDING", 0) + queue.get("IN_PROGRESS", 0)
            abort_btn.set_enabled(s.run_id is not None or waiting_ai > 0)  # capture, or waiting for AI
            reset_btn.set_visibility(s.state == State.ERROR)

            # devices tab
            link = wf.plc_link_status
            link_txt = {1: "link OK", 2: "LINK TIMEOUT (heartbeat)"}.get(link, f"link {link}") \
                if (link is not None and s.plc_connected) else ""
            dev_plc.text = f"{'CONNECTED' if s.plc_connected else 'DISCONNECTED'} - {s.state.value}" \
                + (f" - D1800: {link_txt}" if link_txt else "")
            dev_cam.text = "ready" if s.cameras_ready else "NOT ready"
            if ctx.presence.last_seen:
                ago = time.time() - ctx.presence.last_seen
                dev_ai.text = f"{'online' if ctx.presence.online() else 'offline'} - {ctx.presence.worker}, " \
                              f"last poll {ago:.0f} s ago"
            else:
                dev_ai.text = "never connected"
            dev_queue.text = "Jobs: " + (", ".join(f"{k} {v}" for k, v in store.ai_queue_counts().items()) or "none")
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
            job = store.get_ai_job_for_run(run_id)
            n_images = store.count_images(run_id)
            key = (run_id, n_images, run.status, run.result, job.status if job else None)
            if key == view["key"]:
                return
            view["key"] = key
            summary_card.clear()
            with summary_card:
                run_summary_bar(run, job.status if job else None)
            imgs = store.list_images(run_id)
            # AI result images (stitched/detected) are not shown for now - see ai_result_panel()
            for side, panel in panels.items():
                n = sum(1 for i in imgs if i.side == side)
                panel["title"].text = f"{SIDE_LABEL[side]}  ({n})"
                panel["area"].clear()
                with panel["area"]:
                    image_grid(imgs, side, with_title=False)

        ui.timer(0.3, refresh)
        # keep the S/N box focused for barcode scanners
        sn_input.run_method("focus")
