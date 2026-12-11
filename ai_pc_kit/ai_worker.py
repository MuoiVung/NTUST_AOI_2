r"""AI PC worker - copy the ai_pc_kit folder to the AI PC (or a laptop to test).

    setup.bat                      once (makes .venv, installs Pillow)
    run.bat                        real model   (asks the AOI PC IP the first time)
    run-fake-model.bat             random defects, to test the connection

One board = one job:
  1. GET  /api/ai/jobs/next          "any board?" every second. A job gives:
        folders.F      \\AOI-PC\AIPC_IPC_Testing\aoi_images\{P/N}_{S/N}\{P/N}_{S/N}_F   all front images
        folders.B      ...\{P/N}_{S/N}_B                                          all back images
        result_folder  ...\{P/N}_{S/N}_RESULT                                     write here
  2. run the model on every image of F and B                         -> detect()
  3. write 5 files into result_folder, always (OK or NG):
        {P/N}_{S/N}_result.json
        {P/N}_{S/N}_F_stitched.png   {P/N}_{S/N}_B_stitched.png        patches stitched
        {P/N}_{S/N}_F_detected.png   {P/N}_{S/N}_B_detected.png        stitched + defects
  4. POST /api/ai/jobs/<id>/done     (or /fail {"message": ...} if it cannot finish)

Replace detect() with the real model; keep the rest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

TIMEOUT = 30
PATCH_RE = re.compile(r"_r(\d+)c(\d+)\.(png|jpe?g|bmp|tiff?)$", re.IGNORECASE)  # 250052892_r1c1.png


# --------------------------------------------------------------------------- model
def detect(image_path: Path, fake: bool = False) -> list[dict]:
    """Defects of ONE patch image: [{"type": str, "score": float, "bbox": [x, y, w, h]}] in its pixels.

    Empty list = OK. TODO: call the real model here.
    """
    if not fake:
        return []
    rng = random.Random(hashlib.md5(str(image_path).encode()).hexdigest())
    if rng.random() > 0.1:
        return []
    with Image.open(image_path) as im:
        w, h = im.size
    bw, bh = rng.randint(w // 10, w // 4), rng.randint(h // 10, h // 4)
    return [{"type": rng.choice(["missing_component", "solder_bridge", "scratch"]),
             "score": round(rng.uniform(0.6, 0.99), 2),
             "bbox": [rng.randint(0, w - bw), rng.randint(0, h - bh), bw, bh]}]


# ----------------------------------------------------------------------- one board
def list_patches(folder: Path) -> list[tuple[int, int, Path]]:
    """(row, col, path) of every image named ..._r<row>c<col>.png, sorted."""
    out = []
    for p in folder.iterdir():
        m = PATCH_RE.search(p.name)
        if m and p.is_file():
            out.append((int(m.group(1)), int(m.group(2)), p))
    return sorted(out)


def stitch(patches: list[tuple[int, int, Path]], scale: float = 1.0) -> tuple[Image.Image, dict[str, tuple[int, int]]]:
    """Paste the patches on a grid (no overlap). Returns the image and each file's top-left corner.

    scale < 1 makes a smaller stitched image (the app's built-in mock AI uses 1/8 to stay fast)."""
    with Image.open(patches[0][2]) as first:
        tw, th = max(1, int(first.width * scale)), max(1, int(first.height * scale))
    r0, c0 = min(r for r, _, _ in patches), min(c for _, c, _ in patches)
    rows = max(r for r, _, _ in patches) - r0 + 1
    cols = max(c for _, c, _ in patches) - c0 + 1
    canvas = Image.new("RGB", (cols * tw, rows * th), (40, 40, 40))
    offsets = {}
    for r, c, p in patches:
        xy = ((c - c0) * tw, (r - r0) * th)
        with Image.open(p) as im:
            canvas.paste(im.convert("RGB").resize((tw, th)), xy)
        offsets[p.name] = xy
    return canvas, offsets


def draw_detected(stitched: Image.Image, offsets: dict, defects: list[dict], verdict: str,
                  scale: float = 1.0) -> Image.Image:
    im = stitched.copy()
    d = ImageDraw.Draw(im)
    line = max(3, im.width // 600)
    try:
        font = ImageFont.load_default(size=max(18, im.width // 80))
    except TypeError:  # Pillow < 10.1
        font = ImageFont.load_default()
    for df in defects:
        ox, oy = offsets.get(df.get("image", ""), (0, 0))
        x, y, w, h = (v * scale for v in df["bbox"])  # bbox is in patch pixels
        d.rectangle([ox + x, oy + y, ox + x + w, oy + y + h], outline=(255, 23, 68), width=line)
        d.text((ox + x, max(0, oy + y - 2 * line - 20)), f"{df.get('type', 'defect')} {df.get('score', 0):.2f}",
               fill=(255, 23, 68), font=font)
    color = (0, 170, 0) if verdict == "OK" else (220, 0, 0)
    d.rectangle([0, 0, max(120, im.width // 12), max(60, im.height // 16)], fill=color)
    d.text((10, 6), verdict, fill=(255, 255, 255), font=font)
    return im


def resolve(path: str, server_host: str | None) -> Path:
    r"""\\PC-NAME\share\... ; if the PC name does not resolve on this network, try \\<server IP>\share\..."""
    p = Path(path)
    if p.exists() or not path.startswith("\\\\") or not server_host:
        return p
    rest = path[2:].split("\\", 1)
    by_ip = Path("\\\\" + server_host + "\\" + rest[1]) if len(rest) == 2 else p
    return by_ip if by_ip.exists() else p


def run_board(job: dict, server_host: str | None = None, fake: bool = False, model_version: str = "dev",
              stitch_scale: float = 1.0) -> str:
    """Steps 2-3 for one job: model on every F/B image, write the 5 result files. Returns OK/NG.

    stitch_scale: size of the stitched / detected images (1 = full resolution)."""
    out_dir = resolve(job["result_folder"], server_host)
    out_dir.mkdir(parents=True, exist_ok=True)
    names = job["result_files"]
    report: dict = {"sn": job.get("sn"), "p_no": job.get("p_no"), "model_version": model_version}
    for side in ("F", "B"):
        folder = resolve(job["folders"][side], server_host)
        if not folder.is_dir():
            raise RuntimeError(f"cannot open {folder}")
        patches = list_patches(folder)
        if not patches:
            raise RuntimeError(f"no images in {folder}")
        defects = []
        for _r, _c, path in patches:
            for df in detect(path, fake=fake):
                defects.append({"image": path.name, **df})
        verdict = "NG" if defects else "OK"
        stitched, offsets = stitch(patches, stitch_scale)
        stitched.save(out_dir / names[f"{side}_stitched"], compress_level=1)
        draw_detected(stitched, offsets, defects, verdict, stitch_scale).save(out_dir / names[f"{side}_detected"],
                                                                 compress_level=1)
        report[side] = {"result": verdict, "images": len(patches), "defects": defects}
    report["result"] = "NG" if "NG" in (report["F"]["result"], report["B"]["result"]) else "OK"
    tmp = out_dir / (names["json"] + ".part")
    tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, out_dir / names["json"])  # json last and whole: it marks the result complete
    return report["result"]


# ---------------------------------------------------------------------------- HTTP
def http(method: str, url: str, data: bytes | None = None, content_type: str = "") -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=data, method=method)
    if content_type:
        req.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:  # 4xx/5xx: return the server's message
        return e.code, e.read()


def post_json(url: str, body: dict | None = None) -> None:
    status, reply = http("POST", url, json.dumps(body or {}).encode(), "application/json")
    if status != 200:
        raise RuntimeError(f"POST {url} -> {status} {reply[:300].decode(errors='replace')}")


def main() -> None:
    ap = argparse.ArgumentParser(description="AOI AI PC worker")
    ap.add_argument("--server", required=True, help="http://<AOI-PC-IP>:8080")
    ap.add_argument("--worker", default=os.environ.get("COMPUTERNAME", "ai-pc"), help="name shown on the AOI PC")
    ap.add_argument("--model-version", default="dev")
    ap.add_argument("--fake", action="store_true", help="random defects instead of a model (testing)")
    args = ap.parse_args()
    base = args.server.rstrip("/")
    host = urllib.parse.urlparse(base).hostname
    next_url = f"{base}/api/ai/jobs/next?worker={urllib.parse.quote(args.worker)}"

    print(f"AI worker '{args.worker}' -> {base}   (Ctrl+C to stop)")
    link = ""  # "", "up", "down": print only when it changes
    while True:
        try:
            status, body = http("GET", next_url)
        except (urllib.error.URLError, OSError) as exc:
            if link != "down":
                print(f"cannot reach the AOI PC at {base}: {exc}")
                print("  check: same network? right IP? AOI app running? - retrying every 3 s")
                link = "down"
            time.sleep(3)
            continue
        if link != "up":
            print("connected to the AOI PC - waiting for boards")
            link = "up"
        if status == 204:
            time.sleep(1)
            continue
        if status != 200:
            print(f"server said {status}: {body[:200]!r}")
            time.sleep(3)
            continue

        job = json.loads(body)
        t0 = time.time()
        print(f"job {job['job_id']}: {Path(job['folder_path']).name}  ({job['image_count']} images)")
        try:
            verdict = run_board(job, host, fake=args.fake, model_version=args.model_version)
            post_json(f"{base}/api/ai/jobs/{job['job_id']}/done")
            print(f"  -> {verdict}  ({time.time() - t0:.1f} s)  files in {job['result_folder']}")
        except Exception as exc:  # report instead of leaving the job hanging
            print(f"  -> FAILED: {exc}")
            try:
                post_json(f"{base}/api/ai/jobs/{job['job_id']}/fail", {"message": str(exc)[:500]})
            except Exception:
                pass  # server gone; the job is re-queued after ai.job_timeout_sec


if __name__ == "__main__":
    main()
