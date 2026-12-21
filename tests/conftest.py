from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from aoi.config import AppConfig, CameraConfig
from aoi.core.workflow import State, Workflow
from aoi.db import Store
from aoi.devices.camera import SimCamera
from aoi.devices.plc import MemoryBus, PlcLink
from aoi.integrations.shopfloor import SimShopfloor
from aoi.sim.ai_sim import SimAiPc
from aoi.sim.plc_sim import SimPlc
from aoi.storage import ImageStore


@dataclass
class Rig:
    cfg: AppConfig
    store: Store
    images: ImageStore
    bus: MemoryBus
    sim_plc: SimPlc
    workflow: Workflow
    ai: SimAiPc

    def wait_state(self, state: State, timeout: float = 10.0) -> None:
        end = time.time() + timeout
        while time.time() < end:
            if self.workflow.snapshot().state == state:
                return
            time.sleep(0.02)
        raise AssertionError(f"state {self.workflow.snapshot().state} != {state}; "
                             f"events: {self.workflow.snapshot().events[-8:]}")

    def wait_for(self, predicate, timeout: float = 10.0) -> None:  # noqa: ANN001
        end = time.time() + timeout
        while time.time() < end:
            if predicate():
                return
            time.sleep(0.02)
        raise AssertionError(f"condition not met; events: {self.workflow.snapshot().events[-8:]}")


@pytest.fixture
def rig(tmp_path: Path):
    cfg = AppConfig(data_dir=tmp_path, sim=True)
    cfg.cameras = [CameraConfig("CAM1", "TOP"), CameraConfig("CAM2", "BOTTOM")]
    cfg.plc.start_timeout_sec = 3
    cfg.plc.move_timeout_sec = 3
    cfg.thumbnail_px = 64
    store = Store(cfg.db_path)
    images = ImageStore(cfg.images_dir, cfg.results_dir, tmp_path / "thumbs", cfg.thumbnail_px)
    bus = MemoryBus()
    sim_plc = SimPlc(bus, cfg.plc.registers, move_time_sec=0.01)
    cams = [SimCamera(c, None, size=(320, 240)) for c in cfg.cameras]
    ai = SimAiPc(images, delay_sec=0.05, ng_rate=0)
    ai.is_mock = False  # stands in for the real AI PC: normal folders (mock folders: test_settings.py)
    cfg.ai.ready_timeout_sec = cfg.ai.result_timeout_sec = 5
    cfg.ai.barcode_mode = "test"  # the demo S/Ns have letters; mode scan: test_ai_pc.py
    wf = Workflow(cfg, store, PlcLink(bus, cfg.plc), cams, SimShopfloor(), images, ai)
    sim_plc.start()
    wf.start()
    r = Rig(cfg, store, images, bus, sim_plc, wf, ai)
    r.wait_state(State.IDLE)
    yield r
    wf.shutdown()
    sim_plc.stop()
