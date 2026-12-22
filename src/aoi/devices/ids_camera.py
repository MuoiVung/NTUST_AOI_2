"""Real camera driver: IDS uEye+ cameras through IDS peak (U3-399xCP-C on this machine).

This file is the only place that knows about IDS. It implements the same
Camera interface as SimCamera (open / close / ready / capture), so the
workflow does not change. To use another camera brand later: write one more
class like this one and register its `type` in make_camera() (camera.py).

How it works
  open()     find the camera by serial number or by its name (DeviceUserID,
             e.g. "TOP" / "BOTTOM", set in IDS peak Cockpit), optionally load
             a UserSet, switch to software trigger and start acquisition.
  capture()  drop old frames, send one software trigger, wait for the frame,
             debayer to RGB and save it to the path the app gives (PNG).
  close()    stop acquisition and release the camera.

Camera settings (exposure, gain, white balance, ROI ...) are made in IDS peak Cockpit.
They live in the camera's memory only until it loses power, so the app re-applies
them at EVERY open from a settings file kept with the project:
    camera_settings/TOP.cset, camera_settings/BOTTOM.cset   (config.yaml: settings_file)
Save the current Cockpit settings to those files with  python -m aoi.camtest --save-settings
(Cockpit closed). Alternative: a UserSet stored in the camera (`user_set`). With neither,
the camera keeps whatever it has now (last Cockpit session, or its power-on default).

IDS peak Cockpit must be CLOSED while the app runs: a camera allows only one
program with control access.

Needs:  pip install ids_peak ids_peak_icv   (IDS peak itself is installed on the PC)
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any

from PIL import Image

from ..config import CameraConfig
from .camera import CameraError, publish, temp_path

log = logging.getLogger("aoi.camera")
_lib_lock = threading.Lock()
_lib_users = 0


def _ids():
    """Import IDS modules only when a real camera is used (simulation needs nothing)."""
    try:
        from ids_peak import ids_peak
        from ids_peak_common import PixelFormat
        from ids_peak_icv.pipeline import DefaultPipeline
    except ImportError as exc:  # pragma: no cover - depends on the PC
        raise CameraError(
            "IDS peak Python packages missing: run  .venv\\Scripts\\python -m pip install ids_peak ids_peak_icv"
        ) from exc
    return ids_peak, PixelFormat, DefaultPipeline


def _library_acquire() -> None:
    global _lib_users
    ids_peak, _, _ = _ids()
    with _lib_lock:
        if _lib_users == 0:
            ids_peak.Library.Initialize()
        _lib_users += 1


def _library_release() -> None:
    global _lib_users
    ids_peak, _, _ = _ids()
    with _lib_lock:
        if _lib_users == 0:
            return
        _lib_users -= 1
        if _lib_users == 0:
            ids_peak.Library.Close()


def list_ids_cameras() -> list[dict[str, Any]]:
    """Cameras IDS peak can see now: model, serial, name, and whether we can control them."""
    ids_peak, _, _ = _ids()
    _library_acquire()
    try:
        dm = ids_peak.DeviceManager.Instance()
        dm.Update()
        out = []
        for d in dm.Devices():
            out.append({
                "model": d.ModelName(),
                "serial": d.SerialNumber(),
                "name": d.UserDefinedName(),
                "free": d.IsOpenable(ids_peak.DeviceAccessType_Control),
            })
        return out
    finally:
        _library_release()


def describe(n) -> str:  # noqa: ANN001
    """Key settings as text, for the log (so every board's settings can be traced)."""
    out = []
    for name in ("Width", "Height", "PixelFormat", "ExposureTime", "Gain", "BalanceWhiteAuto"):
        try:
            node = n.FindNode(name)
            v = node.CurrentEntry().SymbolicValue() if hasattr(node, "CurrentEntry") else node.Value()
            out.append(f"{name}={round(v, 1) if isinstance(v, float) else v}")
        except Exception:
            pass
    return ", ".join(out)


def save_settings(serial: str, path: str) -> str:
    """Store the camera's CURRENT settings (e.g. made in Cockpit) to `path`. Returns a summary."""
    ids_peak, _, _ = _ids()
    _library_acquire()
    try:
        dm = ids_peak.DeviceManager.Instance()
        dm.Update()
        desc = next((d for d in dm.Devices() if serial in (d.SerialNumber(), d.UserDefinedName())), None)
        if desc is None:
            raise CameraError(f"camera {serial!r} not found")
        if not desc.IsOpenable(ids_peak.DeviceAccessType_Control):
            raise CameraError(f"camera {serial} is in use (close IDS peak Cockpit / the AOI app)")
        device = desc.OpenDevice(ids_peak.DeviceAccessType_Control)
        n = device.RemoteDevice().NodeMaps()[0]
        n.FindNode("TriggerMode").SetCurrentEntry("Off")  # file must not leave Cockpit in trigger mode
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        n.StoreToFile(str(path))
        text = describe(n)
        del device
        return text
    finally:
        _library_release()


class IdsCamera:
    """One IDS camera, software-triggered. Used from the workflow thread only."""

    def __init__(self, cfg: CameraConfig):
        self.id = cfg.id
        self.side = cfg.side
        self.serial = (cfg.serial or cfg.side).strip()  # serial number or DeviceUserID ("TOP")
        self.user_set = (cfg.user_set or "").strip()
        self.settings_file = (cfg.settings_file or "").strip()
        self.timeout_ms = int(cfg.timeout_ms)
        self._device = None
        self._nodes = None
        self._stream = None
        self._buffers: list[Any] = []
        self._pipeline = None
        self._running = False
        self._lib = False

    # ------------------------------------------------------------------ open / close
    def open(self) -> None:
        if self._running:
            return
        ids_peak, PixelFormat, DefaultPipeline = _ids()
        _library_acquire()
        self._lib = True
        try:
            dm = ids_peak.DeviceManager.Instance()
            dm.Update()
            desc = None
            for d in dm.Devices():
                if self.serial in (d.SerialNumber(), d.UserDefinedName()):
                    desc = d
                    break
            if desc is None:
                seen = ", ".join(f"{d.SerialNumber()}/{d.UserDefinedName() or '-'}" for d in dm.Devices()) or "none"
                raise CameraError(f"{self.id} ({self.side}): camera {self.serial!r} not found (connected: {seen})")
            if not desc.IsOpenable(ids_peak.DeviceAccessType_Control):
                raise CameraError(f"{self.id}: camera {self.serial} is in use by another program "
                                  "(close IDS peak Cockpit)")
            self._device = desc.OpenDevice(ids_peak.DeviceAccessType_Control)
            self._nodes = self._device.RemoteDevice().NodeMaps()[0]
            n = self._nodes

            if self.user_set:
                n.FindNode("UserSetSelector").SetCurrentEntry(self.user_set)
                n.FindNode("UserSetLoad").Execute()
                n.FindNode("UserSetLoad").WaitUntilDone()
            if self.settings_file:
                if not Path(self.settings_file).is_file():  # never shoot with unknown settings
                    raise CameraError(f"{self.id}: settings file not found: {self.settings_file} "
                                      "(python -m aoi.camtest --save-settings)")
                n.LoadFromFile(self.settings_file)
            log.info("%s %s serial %s: %s", self.id, self.side, desc.SerialNumber(), describe(n))

            # software trigger: one frame per TriggerSoftware
            n.FindNode("TriggerSelector").SetCurrentEntry("ExposureStart")
            n.FindNode("TriggerMode").SetCurrentEntry("On")
            n.FindNode("TriggerSource").SetCurrentEntry("Software")

            self._stream = self._device.DataStreams()[0].OpenDataStream()
            payload = n.FindNode("PayloadSize").Value()
            count = max(2, self._stream.NumBuffersAnnouncedMinRequired())
            self._buffers = [self._stream.AllocAndAnnounceBuffer(payload) for _ in range(count)]
            for b in self._buffers:
                self._stream.QueueBuffer(b)

            n.FindNode("TLParamsLocked").SetValue(1)
            self._stream.StartAcquisition()
            n.FindNode("AcquisitionStart").Execute()
            n.FindNode("AcquisitionStart").WaitUntilDone()

            self._pipeline = DefaultPipeline()
            self._pipeline.output_pixel_format = PixelFormat.RGB_8
            self._running = True
        except CameraError:
            self.close()
            raise
        except Exception as exc:
            self.close()
            raise CameraError(f"{self.id}: open failed: {exc}") from exc

    def close(self) -> None:
        ids_peak, _, _ = _ids()
        n = self._nodes
        try:
            if self._running and n is not None:
                n.FindNode("AcquisitionStop").Execute()
            if self._stream is not None:
                try:
                    self._stream.StopAcquisition(ids_peak.AcquisitionStopMode_Default)
                except Exception:
                    pass
                self._stream.Flush(ids_peak.DataStreamFlushMode_DiscardAll)
                for b in self._stream.AnnouncedBuffers():
                    self._stream.RevokeBuffer(b)
            if n is not None:
                n.FindNode("TLParamsLocked").SetValue(0)
                # Leave the camera free-running again: otherwise IDS peak Cockpit opens it still in
                # software-trigger mode and shows a black image (fps 0) until TriggerMode is set Off.
                n.FindNode("TriggerMode").SetCurrentEntry("Off")
        except Exception:
            pass  # camera unplugged etc. - release what we can
        finally:
            self._running = False
            self._buffers = []
            self._stream = None
            self._nodes = None
            self._device = None
            if self._lib:
                self._lib = False
                _library_release()

    def ready(self) -> bool:
        return self._running

    # ------------------------------------------------------------------ capture
    def capture(self, path: Path) -> tuple[int, int]:
        """Trigger one frame and save it to `path`. Returns (width, height)."""
        if not self._running:
            raise CameraError(f"{self.id} not open")
        ids_peak, _, _ = _ids()
        t0 = time.perf_counter()
        try:
            self._drop_old_frames()
            self._nodes.FindNode("TriggerSoftware").Execute()
            self._nodes.FindNode("TriggerSoftware").WaitUntilDone()
            buf = self._stream.WaitForFinishedBuffer(self.timeout_ms)
            try:
                if buf.IsIncomplete():
                    raise CameraError(f"{self.id}: incomplete frame (USB bandwidth?)")
                img = self._pipeline.process(buf.ToImageView())  # Bayer -> RGB, a copy
            finally:
                self._stream.QueueBuffer(buf)
        except CameraError:
            raise
        except ids_peak.TimeoutException as exc:
            raise CameraError(f"{self.id}: no image within {self.timeout_ms} ms") from exc
        except Exception as exc:
            self._running = False  # make the workflow re-open the camera
            raise CameraError(f"{self.id}: capture failed: {exc}") from exc

        t1 = time.perf_counter()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = temp_path(path)
        photo = Image.fromarray(img.to_numpy_array())
        suffix = path.suffix.lower()
        if suffix in (".png", ".bmp", ".tiff"):
            img.save(str(tmp))  # IDS writer, fast
        else:  # .jpg etc.: PIL, quality 95
            photo.save(tmp, quality=95)
        if suffix == ".bmp" and tmp.stat().st_size < img.width * img.height * 3:
            raise CameraError(f"{self.id}: {path.name} was not written completely (disk full?)")
        self.photo = photo
        publish(tmp, path)  # the AI PC never sees a half-written file
        self.timing = {"shot": (t1 - t0) * 1000, "save": (time.perf_counter() - t1) * 1000}
        return img.width, img.height

    def _drop_old_frames(self) -> None:
        """Software trigger mode should leave no frames waiting; drop any just in case."""
        for _ in range(len(self._buffers)):
            try:
                buf = self._stream.WaitForFinishedBuffer(0)
            except Exception:
                return
            self._stream.QueueBuffer(buf)
            time.sleep(0)
