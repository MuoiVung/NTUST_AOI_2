# NTUST AOI – một chương trình desktop duy nhất

[English](README.md) · **Tiếng Việt**

Toàn bộ máy AOI do **một chương trình Python** điều khiển. Chương trình này:

- giao tiếp với PLC (Mitsubishi FX5U, giao thức SLMP),
- ra lệnh chụp cho 2 camera IDS (TOP là mặt trước, BOTTOM là mặt sau),
- lưu ảnh và ghi vào SQLite (không cần cài máy chủ database),
- hiển thị giao diện cho người vận hành (NiceGUI, chạy dạng cửa sổ hoặc trên trình duyệt),
- gửi từng bo đã chụp xong cho máy AI qua HTTP.

Không dùng Docker, PostgreSQL, Node.js, và không có frontend tách riêng.

> **Người mới nên đọc theo thứ tự:** [PROGRESS.vi.md](PROGRESS.vi.md) (đã làm được gì) → README này → [STATUS.md](STATUS.md) (tiến độ, việc còn mở,
> các lưu ý) → [CLAUDE.md](CLAUDE.md) (quy tắc viết code) → code, bắt đầu từ
> [src/aoi/core/workflow.py](src/aoi/core/workflow.py).

---

## 1. Chạy thử trong 5 phút

| Việc | Cách làm |
|---|---|
| Lần đầu trên một máy | double-click `setup.bat` (cần Python 3.10+ trong PATH; tạo thư mục `.venv`) |
| Dùng camera IDS thật (mỗi máy một lần) | cài IDS peak 2.19, rồi chạy `.venv\Scripts\pip install -e .[ids]` |
| Chạy máy thật | double-click icon **NTUST AOI** ngoài Desktop (hoặc `AOI.bat`) |
| Mất icon / người dùng mới | double-click `create-desktop-shortcut.bat` (setup.bat đã tự làm việc này) |
| Tắt app | đóng cửa sổ: app tự tắt camera, kết nối PLC và Mock AI. Abort **không** dừng chuyển động PLC |
| Mô phỏng, không cần phần cứng | double-click `AOI-simulation.bat` |
| Mô phỏng + máy AI/laptop thật | `AOI-simulation-real-AI.bat`, rồi chạy `ai_pc_kit` trên máy AI |
| Chạy test (toàn bộ chạy ở chế độ mô phỏng) | `.venv\Scripts\python -m pytest` |

Chạy từ terminal:

```powershell
.venv\Scripts\python -m aoi --sim --browser
```

| Tham số | Ý nghĩa |
|---|---|
| *(không có)* | PLC thật + camera thật, mở cửa sổ desktop |
| `--sim` | mô phỏng PLC, camera, shopfloor và máy AI; dữ liệu lưu vào `data_sim\` |
| `--sim --no-sim-ai` | mô phỏng máy, phần AI do một máy AI thật làm |
| `--sim --real-cameras` | camera thật; PLC, shopfloor và AI vẫn mô phỏng |
| `--browser` | không mở cửa sổ; vào `http://127.0.0.1:8080` (máy khác: `http://<máy-aoi>:8080`) |

Khi mô phỏng, có thể nhập thử S/N `C26602074` hoặc một số bất kỳ có 9 chữ số (ví dụ `250052892`).

Muốn thử camera mà không cần PLC hay giao diện (nhớ đóng IDS peak Cockpit trước), chạy:

```powershell
.venv\Scripts\python -m aoi.camtest
```

Lệnh này có thêm các tùy chọn: `--list` liệt kê camera; `--rows 2 --cols 3` chụp một lưới nhỏ; `--save-settings` lưu thông số hiện tại của camera ra các file trong `camera_settings/` (xem mục 6).

---

## 2. Máy làm những gì (quy trình)

```
Người vận hành  App AOI (chương trình này)                  PLC                    Máy AI
--------------  --------------------------                  ---                    ------
quét S/N  --->  1 tra shopfloor (P/N, kích thước PCB)
                  hoặc Manual mode (tự nhập S/N, P/N, kích thước)
                2 tạo thư mục {P/N}_{S/N}\
                3 ghi S/N (và kích thước), xung START  --->  tính lưới điểm,
                                                             chạy tới điểm 1
                4 lặp cho từng điểm:               <---    "chụp đi" (M1000)
                    2 camera chụp SONG SONG
                    lưu file -> ghi DB
                    "chụp xong" (M1005)            --->    chạy tới điểm kế
                5 PLC xong -> kiểm tra số ảnh
                6 tạo MỘT việc AI cho cả bo                            <---  GET /api/ai/jobs/next
                                                                             đọc ảnh _F và _B,
                                                                             ghi 5 file kết quả
                7 đọc result.json, lưu OK/NG                           <---  POST .../done
                8 hiện kết quả ở tab Run + History
```

Bo chỉ được gửi cho AI khi PLC đã chạy xong **và** đủ số ảnh (số điểm × 2 camera).
Luôn là máy AI gọi đến máy AOI; máy AOI không bao giờ chủ động gọi máy AI.

---

## 3. Kiến trúc trong một hình

```
            +----------------------------- một tiến trình Python ---------------------------+
            |                                                                              |
 vận hành --+--> ui.py (NiceGUI)         api.py (FastAPI, chung web server) <--------------+-- máy AI
            |      |  đọc snapshot()        |  đọc/ghi DB                                  |   máy khác
            |      |  gửi lệnh              |                                               |
            |      v                        v                                               |
            |   core/workflow.py  ------>  db.py (SQLite: data\aoi.db)                      |
            |   MỘT luồng worker            storage.py (tên thư mục/file, ảnh thu nhỏ)      |
            |      |        \                                                               |
            |      |         +-- luồng heartbeat (M1500 mỗi 0,5 s)                          |
            |      v                                                                        |
            |   devices/plc.py ----- SLMP TCP ------------------------------------------>  PLC |
            |   devices/camera.py / ids_camera.py ---- USB3 -------------------------->  2 camera |
            |   integrations/shopfloor.py ---- HTTP ----------------------------------->  shopfloor |
            +------------------------------------------------------------------------------+
```

Các quy tắc vàng (đầy đủ trong [CLAUDE.md](CLAUDE.md)):

1. **Chỉ `core/workflow.py` được nói chuyện với PLC và camera.** UI và API không bao giờ làm việc đó. Chúng chỉ đọc `workflow.snapshot()` và database, và gửi lệnh bằng `request_start / request_abort / request_reset`.
2. **Mọi câu SQL nằm trong `db.py`.** **Mọi quy tắc đặt tên thư mục/file nằm trong `storage.py`.** **Mọi thông số máy nằm trong `config.yaml` + `config.py`.** Không viết cứng IP hay đường dẫn trong code.
3. **Phần cứng mới thì viết class mới theo interface sẵn có** (`RegisterBus` cho PLC, `Camera` cho camera). Viết kèm một bản mô phỏng để test vẫn chạy được khi không có phần cứng.

---

## 4. Bản đồ code

```
config.yaml                  cấu hình máy: IP + địa chỉ thanh ghi PLC, camera, thư mục, shopfloor, thư mục chia sẻ cho AI
camera_settings/TOP.cset     thông số camera IDS, nạp lại mỗi lần mở camera (BOTTOM.cset cũng vậy)
src/aoi/
  __main__.py                khởi động và các tham số dòng lệnh (python -m aoi)
  app.py                     tạo mọi đối tượng và nối chúng lại (Context); xử lý lúc bật/tắt app
  config.py                  đọc config.yaml thành dataclass; ghi đè khi chạy --sim
  core/workflow.py           QUY TRÌNH CHÍNH: state machine + luồng worker + luồng heartbeat
  devices/plc.py             SlmpBus (TCP thật) / MemoryBus (mô phỏng); PlcLink (giao thức mô phỏng);
                             ExcelPlcLink (giao thức PLC thật); serpentine() đổi số điểm -> hàng/cột
  devices/camera.py          interface Camera, SimCamera, hàm tạo camera make_camera()
  devices/ids_camera.py      driver IDS peak: trigger bằng phần mềm, file thông số, lưu PNG
  integrations/shopfloor.py  tra shopfloor bằng S/N qua HTTP + shopfloor mô phỏng
  db.py                      các bảng SQLite (SQLAlchemy) và mọi câu truy vấn
  storage.py                 cấu trúc thư mục đã thống nhất với nhóm AI, tên file kết quả, ảnh thu nhỏ
  api.py                     API giao việc cho máy AI + API chỉ đọc cho các máy khác
  ui.py                      các màn hình: Run / History / Devices / Settings
  camtest.py                 công cụ thử camera (python -m aoi.camtest)
  sim/plc_sim.py             PLC mô phỏng (tự tính lưới điểm, yêu cầu chụp)
  sim/ai_sim.py              máy AI giả có sẵn trong app (công tắc "Mock AI PC"); dùng lại ai_pc_kit/ai_worker.py
tests/                       pytest; toàn bộ chạy ở chế độ mô phỏng (conftest.py dựng một app mô phỏng)
ai_pc_kit/                   chép sang máy AI: ai_worker.py + các file .bat cài/chạy + README
docs/                        sơ đồ quy trình, slide của nhóm phần cứng, ghi chú thảo luận (thao_luan/)
data/                        tạo ra khi chạy: aoi.db, thumbs\, logs\aoi.log   (không đưa vào git)
```

Muốn làm gì thì đọc ở đâu:

| Tôi muốn… | Đọc |
|---|---|
| hiểu luồng chạy | `core/workflow.py`: đọc docstring, rồi lần lượt `_begin_run` → `_tick_wait_plc` → `_tick_capturing` → `_capture_point` → `_finish_run` |
| đổi địa chỉ thanh ghi PLC | `config.yaml` → `plc.registers` |
| đổi cách bắt tay với PLC | `ExcelPlcLink` trong `devices/plc.py` (sửa luôn `sim/plc_sim.py` và test cho khớp) |
| sửa một màn hình | `ui.py`: `register_ui()` dựng các tab; `refresh()` vẽ lại theo timer 0,3 s |
| đổi tên thư mục/file | chỉ sửa `storage.py` |
| thêm cột hoặc bảng | chỉ sửa `db.py` (`_add_missing_columns` tự thêm cột mới vào DB cũ) |
| đổi dữ liệu gửi cho máy AI | `api.py` → `next_job` (**báo nhóm AI**; sửa luôn `ai_pc_kit` và `sim/ai_sim.py` cho khớp) |
| dùng camera hãng khác | viết class mới có `open / close / ready / capture(path)` và thêm `type` trong `make_camera()` |

---

## 5. Các khái niệm chính

### 5.1 Các trạng thái của workflow (`core/workflow.py`)

```
CONNECTING --(PLC + camera OK)--> IDLE --(Start)--> LOOKUP --> SENDING --> WAIT_PLC
     ^                             ^                                          |
     |                             |                        yêu cầu chụp đầu tiên
 mất kết nối                       |                                          v
 (tự thử lại)                      +---------- FINISHING <--(PLC xong)-- CAPTURING (lặp từng điểm)
                                                                              |
  bất kỳ lỗi nào ------------------------------------------------------> ERROR --(Reset)--> IDLE
```

- Luồng worker lặp lại vài chục ms một lần. Mỗi lần lặp, nó xử lý các lệnh UI trong hàng đợi, rồi gọi `_tick()` theo trạng thái hiện tại.
- **Hết thời gian chờ:** `plc.start_timeout_sec` khi chờ yêu cầu chụp đầu tiên quá lâu; `plc.move_timeout_sec` khi chờ yêu cầu chụp kế tiếp quá lâu.
- **Lỗi:** camera lỗi hoặc thiếu ảnh thì app chuyển sang `ERROR`, người vận hành phải bấm Reset. Mất kết nối PLC thì app chuyển về `CONNECTING` và tự thử lại.
- **Abort** chỉ dừng lượt chạy trong app (lượt chạy chuyển sang `ABORTED`). Nó **không** dừng chuyển động của PLC; muốn dừng máy thì dùng HMI hoặc nút dừng khẩn. Nếu bấm Abort khi bo đang chờ AI, việc AI đó sẽ bị hủy.

### 5.2 Database (`db.py`, file `data\aoi.db`)

| Bảng | Mỗi dòng là | Cột chính |
|---|---|---|
| `runs` | một lượt kiểm tra bo | `sn, p_no, pcb_length_mm, pcb_width_mm, status, result, folder` |
| `images` | một ảnh camera | `run_id, side (TOP/BOTTOM), row, col (đếm từ 0), rel_path, thumb_rel_path, result` |
| `ai_jobs` | một bo gửi cho AI | `run_id, status, worker, attempts, result_json` |
| `settings` | một giá trị trên màn Settings | `key, value` (ví dụ FOV) |
| `event_log` | một dòng log hiện trên UI | `ts, level, source, message, run_id` |

Trạng thái của từng bảng:

- **`runs.status`:** `RUNNING → AI_PENDING → DONE`, hoặc `ERROR`, hoặc `ABORTED`. Cột `runs.result` nhận giá trị `OK` hoặc `NG`.
- **`ai_jobs.status`:** `PENDING → IN_PROGRESS → DONE`, hoặc `FAILED`, hoặc `CANCELLED`. Việc không được trả lời trong `ai.job_timeout_sec` thì quay về `PENDING`.

### 5.3 Cấu trúc thư mục (`storage.py`, đã thống nhất với nhóm AI)

```
<images_dir>\                                 ví dụ %USERPROFILE%\Desktop\AIPC_IPC_Testing\aoi_images
    {P/N}_{S/N}\                              một bo = một việc AI
        {P/N}_{S/N}_F\{S/N}_r1c1.png ...      camera TOP (mặt trước); hàng/cột trong tên file đếm từ 1
        {P/N}_{S/N}_B\{S/N}_r1c1.png ...      camera BOTTOM (mặt sau)
        {P/N}_{S/N}_RESULT\                   máy AI ghi: result.json + ảnh ghép F/B + ảnh đánh dấu lỗi F/B
    {P/N}_{S/N}_2\                            cùng bo đó được kiểm tra lại
```

- Máy AI thấy cùng thư mục này qua thư mục chia sẻ Windows `ai.shared_images_root`.
- Ảnh thu nhỏ cho UI nằm riêng trong `data\thumbs`, nên máy AI chỉ thấy ảnh thật.
- Trong DB, hàng/cột đếm từ 0. Trong tên file, hàng/cột đếm từ 1.

### 5.4 Bắt tay với PLC (PLC thật, `ExcelPlcLink`)

Lấy file Excel bảng thanh ghi của nhóm PLC làm chuẩn. Chương trình ladder của họ vẫn đang phát triển.
Các địa chỉ nằm trong `config.yaml`:

| Tín hiệu | Địa chỉ | Chiều | Ý nghĩa |
|---|---|---|---|
| S/N | D4000 (32 bit) | PC→PLC | S/N dạng số (S/N có chữ thì gửi 0 và ghi log) |
| START | M10 | PC→PLC | xung 0,3 s; PLC phải đã về gốc và ở chế độ tự động |
| yêu cầu chụp | M1000 | PLC→PC | ON = đã tới điểm, chụp đi |
| điểm hiện tại | D922 | PLC→PC | 1…tổng; hàng/cột tính theo kiểu zig-zag dọc trục X (`serpentine`, D906 điểm mỗi hàng) |
| tổng số điểm | D920 | PLC→PC | lưới = ceil(chiều X của bo / FOV) × ceil(chiều Y của bo / FOV) |
| chụp xong | M1005 | PC→PLC | 1 = đã lưu ảnh **và** đã ghi DB; app tự xóa bit này khi M1000 tắt |
| trạng thái | D1000 | PLC→PC | 0 rảnh, 1 đang chụp, 2 đang di chuyển |
| heartbeat | M1500 | hai chiều | PLC đặt 1, PC ghi 0 mỗi 0,5 s (luồng riêng) |
| trạng thái kết nối | D1800 | PLC→PC | 1 OK, 2 mất heartbeat (hiện ở tab Devices) |

Lưu ý:

- **Kích thước bo và FOV:** mặc định nhập trên HMI (`write_sizes: false`). FOV nằm ở D990, đơn vị mm.
- **Chỉ một kết nối:** PLC chỉ nhận **một** kết nối SLMP (192.168.125.10:5000). Khi app đang chạy, công cụ khác không kết nối được vào cổng này.
- **Khi mô phỏng:** PLC mô phỏng (`sim/plc_sim.py`) dùng giao thức "app" đơn giản hơn, với địa chỉ mặc định trong `config.py`. Chạy `--sim` luôn dùng giao thức này.

### 5.5 Camera (`devices/ids_camera.py`)

- Hai camera IDS U3-399xCP-C (4504 × 4504, ảnh màu). App tìm camera theo số serial ghi trong `config.yaml`.
- Trigger bằng phần mềm. Mỗi điểm, 2 camera chụp song song, mất khoảng 1,4 s.
- Ảnh lưu dạng PNG, khoảng 61 MB mỗi ảnh.
- **Thông số camera** (phơi sáng, gain, cân bằng trắng…) lấy từ `camera_settings/<side>.cset` và được nạp lại mỗi lần mở camera. Thiếu file thì camera báo lỗi, để không bao giờ chụp với thông số không rõ.
- **Mỗi lúc chỉ một chương trình được dùng camera.** Đóng IDS peak Cockpit trước khi mở app; tắt app trước khi mở Cockpit.

### 5.6 Giao kèo với máy AI (`api.py`, chi tiết trong [ai_pc_kit/README.md](ai_pc_kit/README.md))

```
GET  /api/ai/jobs/next?worker=<tên>    200 {job_id, folders:{F,B}, result_folder, result_files, sn, p_no, ...}
                                       204 không có việc        (máy AI hỏi khoảng 1 s một lần)
(máy AI ghi 5 file vào result_folder)
POST /api/ai/jobs/<job_id>/done        409 thiếu file / việc đã bị hủy, 422 result.json sai
POST /api/ai/jobs/<job_id>/fail        {"message": "..."}
```

API chỉ đọc cho các máy khác gồm: `/api/status`, `/api/runs`, `/api/runs/<id>`, `/api/runs/<id>/result/<key>`, `/api/images/<id>/file`.

Công tắc **Mock AI PC** trên thanh tiêu đề bật một máy AI giả có sẵn trong app, dùng khi chưa có máy AI kết nối. Máy AI giả ghi kết quả GIẢ (model `sim`), mất khoảng 12 s mỗi bo, và ghép ảnh ở 1/8 kích thước.

---

## 6. Việc thường làm

**Đổi thông số camera:**

1. Tắt app.
2. Chỉnh thông số trong IDS peak Cockpit.
3. **Đóng Cockpit.**
4. Chạy `.venv\Scripts\python -m aoi.camtest --save-settings`.
5. Mở lại app.

Mỗi lần mở camera, log của app (`data\logs\aoi.log`) in ra phơi sáng và gain đã nạp, để bạn kiểm tra.

**Đổi FOV:** chỉnh ở tab Settings (lưu trong DB). Với PLC thật, FOV cũng phải nhập trên HMI.

**Máy AI không kết nối được:** mở cổng 8080 trên máy AOI (chạy PowerShell bằng quyền administrator):

```powershell
New-NetFirewallRule -DisplayName "AOI app 8080" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow
```

**Trước khi commit:**

1. Chạy `.venv\Scripts\python -m pytest`; tất cả test phải qua.
2. Chạy thử `python -m aoi --sim --browser`.
3. Thêm test nếu có hành vi workflow mới.
4. Cập nhật [STATUS.md](STATUS.md).

---

## 7. Xử lý sự cố

| Hiện tượng | Nguyên nhân / cách xử lý |
|---|---|
| Camera báo lỗi "in use" / BadAccess | IDS peak Cockpit (hoặc một app khác) đang giữ camera: đóng nó lại |
| Cockpit hiện màn hình đen, 0 fps | camera còn ở chế độ trigger: đặt Trigger Mode Off (giờ app tự làm việc này khi tắt) |
| "settings file not found" | chạy `python -m aoi.camtest --save-settings` (với Cockpit đã đóng) |
| App kẹt ở CONNECTING | không tới được PLC: kiểm tra dây mạng, IP máy PC phải thuộc dải 192.168.125.x, hoặc công cụ khác đang chiếm kết nối SLMP duy nhất |
| "PLC did not request the first capture" | PLC chưa về gốc, chưa ở chế độ tự động (D50=2), hoặc không nhận lệnh START |
| D1800 báo LINK TIMEOUT | heartbeat không được xóa trong 3 s: app bị treo hoặc mạng bị rớt |
| Màn Run đứng ở "Waiting for AI PC" | không có máy AI nào đang hỏi việc: bật Mock AI PC, hoặc chạy `ai_pc_kit` trên máy AI |
| `ModuleNotFoundError: aoi` | phải chạy từ thư mục `aoi_app` bằng `.venv\Scripts\python` |

---

## 8. Việc còn mở

Chi tiết xem [STATUS.md](STATUS.md), mục 4. Tóm tắt:

- Tên file kết quả AI và định dạng `result.json` vẫn là tạm thời (`RESULT_FILES` trong `storage.py`).
- Chưa rõ trường nào của shopfloor chứa P/N (`integrations/shopfloor.py`).
- Bảng thanh ghi Excel còn thiếu bit START, ALL DONE và hàng/cột.
- Chưa test với máy AI thật đặt trên máy khác.
