"""PNG / BMP, the preview made from memory, and the state of every device on its own."""

from __future__ import annotations

import pytest
from PIL import Image

from aoi.config import CameraConfig
from aoi.core.workflow import StartRequest, State
from aoi.storage import ImageStore


def test_a_board_with_bmp_photos(rig):
    rig.images.set_format("bmp")
    rig.workflow.request_start(StartRequest("250052892"))
    rig.wait_for(lambda: rig.store.list_runs(1) and rig.store.list_runs(1)[0].status in ("DONE", "ERROR"))
    run = rig.store.list_runs(1)[0]
    photos = rig.store.list_images(run.id)
    assert run.status == "DONE" and len(photos) == 12
    for p in photos:
        assert p.rel_path.endswith(".bmp") and rig.images.abs_image(p.rel_path).read_bytes()[:2] == b"BM"
        assert p.thumb_rel_path.endswith(".jpg") and rig.images.abs_thumb(p.thumb_rel_path).is_file()
    assert all(cam.photo is None for cam in rig.workflow.cameras)    # 61 MB each are not kept


def test_photo_format_is_png_until_changed_in_settings(tmp_path):
    images = ImageStore(tmp_path / "i", tmp_path / "d", tmp_path / "t")
    assert images.image_rel_path("P_S", "S", "TOP", 0, 1) == "P_S_T/S_r1c2.png"
    images.set_format("bmp")
    assert images.image_rel_path("P_S", "S", "TOP", 0, 1) == "P_S_T/S_r1c2.bmp"
    with pytest.raises(ValueError):
        images.set_format("jpg")
    assert images.image_format == "bmp"


def test_cameras_are_open_before_the_plc_is_connected(rig):
    """Opening a camera holds up the heartbeat: the PLC must not be waiting for it yet."""
    wf, order = rig.workflow, []
    for cam in wf.cameras:
        cam.open = lambda real=cam.open, side=cam.side: (order.append(side), real())
    connect = wf.plc.connect
    wf.plc.connect = lambda: (order.append("PLC"), connect())
    for cam in wf.cameras:
        cam.close()
    rig.bus.close()
    rig.wait_for(lambda: "PLC" in order)
    rig.wait_state(State.IDLE, timeout=8)
    assert order == ["TOP", "BOTTOM", "PLC"]


def test_preview_from_memory_is_the_same_as_from_the_file(tmp_path):
    images = ImageStore(tmp_path / "i", tmp_path / "d", tmp_path / "t", 360)
    photo = Image.new("RGB", (4504, 4504), (200, 30, 10))
    photo.paste((10, 60, 220), (0, 0, 2252, 2252))
    photo.save(tmp_path / "i" / "a.bmp")
    photo.save(tmp_path / "i" / "b.bmp")
    a, b = images.make_thumbnail("a.bmp"), images.make_thumbnail("b.bmp", photo)
    assert images.abs_thumb(a).read_bytes() == images.abs_thumb(b).read_bytes()
    with Image.open(images.abs_thumb(b)) as t:
        assert t.size == (360, 360)
        for pos, want in (((90, 90), (10, 60, 220)), ((270, 270), (200, 30, 10))):
            assert all(abs(x - y) < 12 for x, y in zip(t.getpixel(pos), want))


def test_one_camera_missing_does_not_hide_the_plc(rig):
    wf, cam = rig.workflow, rig.workflow.cameras[1]
    open_, connects = cam.open, []
    connect = wf.plc.connect
    wf.plc.connect = lambda: (connects.append(1), connect())

    def broken():
        raise RuntimeError("stream not available")
    cam.open = broken
    wf.cameras[0].close()
    cam.close()
    rig.bus.close()                                                  # everything has to connect again
    rig.wait_for(lambda: "Camera BOTTOM: stream" in wf.snapshot().message)
    s = wf.snapshot()
    assert s.state == State.CONNECTING and s.plc_connected and s.cameras == {"TOP": True, "BOTTOM": False}
    assert not s.cameras_ready and "PLC" not in s.message
    cam.open = open_
    rig.wait_state(State.IDLE, timeout=8)
    assert connects == [1] and wf.snapshot().cameras_ready           # the PLC link was not cut for the camera


@pytest.mark.parametrize("ext", ["png", "bmp"])
def test_ids_driver_saves_the_right_picture(tmp_path, ext):
    """The real driver code with a stand-in for the camera itself (needs the IDS packages)."""
    icv, common = pytest.importorskip("ids_peak_icv"), pytest.importorskip("ids_peak_common")
    pytest.importorskip("ids_peak")
    np = pytest.importorskip("numpy")
    from aoi.devices.ids_camera import IdsCamera
    pixels = np.random.default_rng(1).integers(0, 255, (48, 64, 3), dtype=np.uint8)
    picture = icv.Image.create_from_np_array(common.PixelFormat.RGB_8, common.Size(64, 48), pixels)

    class Any_:
        def __getattr__(self, name):
            return lambda *a: Any_()
    cam = IdsCamera(CameraConfig("CAM1", "TOP", type="ids", serial="1"))
    cam._running, cam._nodes, cam._buffers = True, Any_(), []
    cam._stream = Any_()
    buffer = type("Buffer", (), dict(IsIncomplete=lambda s: False, ToImageView=lambda s: None))()
    cam._stream.WaitForFinishedBuffer = lambda ms: buffer
    cam._pipeline = type("Pipeline", (), dict(process=lambda s, v: picture))()
    path = tmp_path / "x_T" / f"1_r1c1.{ext}"
    assert cam.capture(path) == (64, 48)
    with Image.open(path) as saved:
        assert np.array_equal(np.asarray(saved.convert("RGB")), pixels)
    assert np.array_equal(np.asarray(cam.photo), pixels) and set(cam.timing) == {"shot", "save"}
    assert [f.name for f in tmp_path.rglob("*") if f.is_file()] == [path.name]
