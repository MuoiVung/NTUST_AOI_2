# NTUST AOI – một chương trình desktop duy nhất

[English](README.md) · **Tiếng Việt**

Toàn bộ máy AOI do **một chương trình Python** điều khiển. Chương trình này:

- giao tiếp với PLC (Mitsubishi FX5U, giao thức SLMP),
- ra lệnh chụp cho 2 camera IDS (mặt TOP và mặt BOTTOM),
- lưu ảnh và ghi vào SQLite (không cần cài máy chủ database),
- hiển thị giao diện cho người vận hành (NiceGUI, chạy dạng cửa sổ hoặc trên trình duyệt),
- báo cho máy AI qua HTTP bo nào sắp chụp, rồi hiển thị kết quả.

Không dùng Docker, PostgreSQL, Node.js, và không có frontend tách riêng.

> **Mỗi version đã thay đổi gì:** [RELEASE_NOTES.vi.md](RELEASE_NOTES.vi.md).
>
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
| Tắt app | đóng cửa sổ: app tự tắt camera, kết nối PLC và gửi `stop` cho máy AI (hỏi Yes/No nếu bo chưa xong). Nút Stop **không** dừng chuyển động PLC |
| Mô phỏng, không cần phần cứng | double-click `AOI-simulation.bat` |
| Mô phỏng + máy AI/laptop thật | `AOI-simulation-real-AI.bat` (cần `AOI_API_TOKEN`, xem 5.6) |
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

Khi mô phỏng, có thể nhập một S/N bất kỳ có 9 chữ số (ví dụ `250052892`). Máy AI chỉ nhận S/N gồm chữ số.

Không dùng `--sim` thì vẫn mô phỏng từng phần được ngay trong app: Settings → **Manual** (xem 5.7).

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
                  hoặc tự nhập P/N, kích thước (shopfloor mô phỏng)
                2 xóa ảnh dở dang của lần chạy bị dừng (nếu có)
                3 đọc lưới x = D906, y = D914       <---    tính từ kích thước trên HMI
                  P/N mới: stop, start(P/N, x, y)  ------------------>  nạp mã hàng
                  scan(S/N), chờ báo "đã nhận"     <----------------->  chờ ảnh
                  ghi S/N, xung START              --->    tính lưới điểm,
                                                             chạy tới điểm 1
                4 lặp cho từng điểm:               <---    "chụp đi" (M1000)
                    2 camera chụp SONG SONG
                    lưu file -> ghi DB  ------------------------------->  tự đọc ảnh
                    PLC còn ở đúng điểm này?
                    "chụp xong" (M1005)            --->    chạy tới điểm kế
                5 PLC xong -> kiểm tra số ảnh
                6 chờ kết quả mới                  <----------------- ghi done\{P/N}\{ID}\
                7 đọc result.json, lưu OK/NG, xóa ảnh gốc của bo cũ
                8 hiện kết quả ở tab Run + History
```

Máy AOI gọi máy AI, không có chiều ngược lại. Bo tiếp theo cùng P/N thì chỉ gửi `scan`.

---

## 3. Kiến trúc trong một hình

```
            +----------------------------- một tiến trình Python ---------------------------+
            |                                                                              |
 vận hành --+--> ui.py (NiceGUI)         api.py (FastAPI, chung web server) <--------------+-- máy khác
            |      |  đọc snapshot()        |  đọc DB                                      |
            |      |  gửi lệnh              |                                               |
            |      v                        v                                               |
            |   core/workflow.py  ------>  db.py (SQLite: data\aoi.db)                      |
            |   MỘT luồng worker            storage.py (tên thư mục/file, ảnh thu nhỏ)      |
            |      |        \                                                               |
            |      |         +-- luồng heartbeat (M1500 mỗi 0,5 s)                          |
            |      v                                                                        |
            |   devices/plc.py ----- SLMP TCP ------------------------------------------>  PLC |
            |   devices/camera.py / ids_camera.py ---- USB3 -------------------------->  2 camera |
            |   integrations/ai_pc.py ---- HTTP --------------------------------------->  máy AI |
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
config.yaml                  cấu hình máy: IP + địa chỉ thanh ghi PLC, camera, thư mục, shopfloor, địa chỉ máy AI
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
  integrations/ai_pc.py      gọi máy AI qua HTTP: status / start / scan / stop + mã lỗi
  integrations/shopfloor.py  tra shopfloor bằng S/N qua HTTP + shopfloor mô phỏng
  admin.py                   mật khẩu admin của tab Settings (chỉ lưu dạng băm)
  db.py                      các bảng SQLite (SQLAlchemy) và mọi câu truy vấn
  logfiles.py                mỗi ngày một file log, tự xóa file cũ
  storage.py                 cấu trúc thư mục đã thống nhất với nhóm AI, đọc result.json, ảnh thu nhỏ
  api.py                     API chỉ đọc cho các máy khác
  ui.py                      các màn hình: Run / History / Devices / Settings
  camtest.py                 công cụ thử camera (python -m aoi.camtest)
  sim/plc_sim.py             PLC mô phỏng (tự tính lưới điểm, yêu cầu chụp)
  sim/ai_sim.py              máy AI mô phỏng có sẵn trong app, kết quả ngẫu nhiên
  window_guard.py            hỏi Yes/No khi đóng cửa sổ lúc bo chưa xong
tests/                       pytest; toàn bộ chạy ở chế độ mô phỏng (conftest.py dựng một app mô phỏng)
ai_pc_kit/                   KHÔNG CÒN DÙNG từ 2026-12-21 (thiết kế cũ, máy AI tự hỏi việc)
docs/                        sơ đồ quy trình, slide của nhóm phần cứng, ghi chú thảo luận (thao_luan/)
data/                        tạo ra khi chạy: aoi.db, thumbs\, logs\aoi-<ngày>.log   (không đưa vào git)
```

Muốn làm gì thì đọc ở đâu:

| Tôi muốn… | Đọc |
|---|---|
| hiểu luồng chạy | `core/workflow.py`: đọc docstring, rồi lần lượt `_begin_run` → `_tick_ai_prepare` → `_tick_wait_plc` → `_tick_capturing` → `_capture_point` → `_finish_run` → `_tick_wait_ai` |
| đổi địa chỉ thanh ghi PLC | `config.yaml` → `plc.registers` |
| đổi cách bắt tay với PLC | `ExcelPlcLink` trong `devices/plc.py` (sửa luôn `sim/plc_sim.py` và test cho khớp) |
| sửa một màn hình | `ui.py`: `register_ui()` dựng các tab; `refresh()` vẽ lại theo timer 0,3 s |
| đổi tên thư mục/file | chỉ sửa `storage.py` |
| thêm cột hoặc bảng | chỉ sửa `db.py` (`_add_missing_columns` tự thêm cột mới vào DB cũ) |
| đổi dữ liệu gửi cho máy AI | `integrations/ai_pc.py` (API của nhóm AI; sửa luôn `sim/ai_sim.py` cho khớp) |
| dùng camera hãng khác | viết class mới có `open / close / ready / capture(path)` và thêm `type` trong `make_camera()` |

---

## 5. Các khái niệm chính

### 5.1 Các trạng thái của workflow (`core/workflow.py`)

```
CONNECTING --(PLC + camera OK)--> IDLE --(Start)--> LOOKUP --> AI_PREPARE --> SENDING --> WAIT_PLC
     ^                             ^                                          |
     |                             |                        yêu cầu chụp đầu tiên
 mất kết nối                       |                                          v
 (tự thử lại)                      +-- WAIT_AI <-- FINISHING <--(PLC xong)-- CAPTURING (lặp từng điểm)
                                                                              |
  bất kỳ lỗi nào ------------------------------------------------------> ERROR --(Reset)--> IDLE
```

- Luồng worker lặp lại vài chục ms một lần. Mỗi lần lặp, nó xử lý các lệnh UI trong hàng đợi, rồi gọi `_tick()` theo trạng thái hiện tại.
- **Hết thời gian chờ:** `plc.start_timeout_sec` khi chờ yêu cầu chụp đầu tiên quá lâu; `plc.move_timeout_sec` khi chờ yêu cầu chụp kế tiếp quá lâu.
- **Máy quét mã** (Honeywell 1900, USB, hoạt động như bàn phím, không cần driver). Auto: quét xong app tự hỏi shopfloor và chạy bo. Manual: quét hoặc gõ để điền S/N, rồi người vận hành bấm Start. S/N chỉ gồm chữ số. Con trỏ ở đâu trên trang cũng được, trừ ô tìm kiếm và các ô trong Settings; cửa sổ app phải ở trên cùng. App không nhận mã khi đang chạy bo, khi đang báo lỗi (bấm Reset trước) và khi đang mở tab Settings.
- **Kết nối:** PLC và từng camera kết nối riêng. Thanh trên cùng ghi rõ camera nào đang thiếu.
- **Lỗi:** thiếu ảnh thì app chuyển sang `ERROR`, người vận hành phải bấm Reset. Camera lỗi thì app báo ngay, và chuyển sang `ERROR` khi máy đã đi hết đường (giống trường hợp bỏ qua điểm bên dưới); bấm Reset thì app mở lại camera. Mất kết nối PLC thì app chuyển về `CONNECTING` và tự thử lại.
- **Bỏ qua điểm:** các điểm phải tới lần lượt, và chụp xong thì PLC vẫn phải còn ở đúng điểm đó. Nếu không, app báo lỗi ngay và không chụp nữa, nhưng vẫn báo "chụp xong" cho PLC để máy đi hết đường; sau đó bo chuyển sang `ERROR`. Bo này không bao giờ có kết quả AI.
- Màn hình hiện **RUNNING** từ lúc bấm Start đến khi có kết quả AI; nút Stop chỉ bấm được trong lúc đó.
- **Stop** chỉ dừng lượt chạy trong app (lượt chạy chuyển sang `ABORTED`). Nó **không** dừng chuyển động của PLC; muốn dừng máy thì dùng HMI hoặc nút dừng khẩn. App hỏi Yes/No trước, rồi gửi `stop` cho máy AI.
- **Bo được tính là "đang chạy" cho tới khi có kết quả AI.** Lúc đó mới chạy được bo tiếp theo. Trong khi chạy, toàn bộ Settings bị khóa.

### 5.2 Database (`db.py`, file `data\aoi.db`)

| Bảng | Mỗi dòng là | Cột chính |
|---|---|---|
| `runs` | một lượt kiểm tra bo | `sn, p_no, pcb_length_mm, pcb_width_mm, status, result, folder, result_dir, result_json, barcode_mode, simulated, mock_ai, grid_x, grid_y` |
| `images` | một ảnh camera | `run_id, side (TOP/BOTTOM), row, col (đếm từ 0), rel_path, thumb_rel_path, result` |
| `settings` | một giá trị trên màn Settings | `key, value` (FOV, Auto / Manual, các phần mô phỏng, thời gian chờ AI, mật khẩu admin dạng băm) |
| `event_log` | một dòng log hiện trên UI | `ts, level, source, message, run_id` |

Trạng thái của từng bảng:

- **`runs.status`:** `RUNNING → AI_PENDING → DONE`, hoặc `ERROR`, hoặc `ABORTED`. Cột `runs.result` nhận giá trị `OK` hoặc `NG`.

### 5.3 Cấu trúc thư mục (`storage.py`, theo windows_ipc v3 của nhóm AI)

```
<images_dir>\                                 ví dụ %USERPROFILE%\Desktop\AIPC_IPC_Testing\aoi_images
    {P/N}_{S/N}_T\{S/N}_r1c1.png ...          camera TOP; hàng/cột trong tên file đếm từ 1
    {P/N}_{S/N}_B\{S/N}_r1c1.png ...          camera BOTTOM, tên file giống mặt TOP
    {P/N}_{S/N}_T_2\  {P/N}_{S/N}_B_2\        cùng bo đó được chụp lại, rồi _3 ...
<results_dir>\                                ví dụ %USERPROFILE%\Desktop\AIPC_IPC_Testing\done
    {P/N}\{S/N}\                              MÁY AI TẠO: result.json + 4 ảnh ghép
    {P/N}\{S/N}_2\                            kết quả lần chạy lại, rồi _3 ...
```

- **Mã lần kiểm tra (inspection ID):** lần đầu là `{S/N}`, chạy lại cùng bo là `{S/N}_2`, `{S/N}_3`… Ở mode `scan`, máy AI cấp mã này khi trả lời lệnh `scan`, và ảnh được lưu vào thư mục của đúng lần đó. Ở mode `test`, app tự đếm. Kết quả của các lần đã xong không bao giờ bị đụng tới. Tên file ảnh vẫn dùng S/N gốc.
- **Chỉ giữ ảnh gốc của 5 bo gần nhất** (`keep_photos_boards` trong `config.yaml`; khoảng 730 MB mỗi bo 6 điểm). Khi bo thứ 6 có kết quả AI (OK hay NG), ảnh gốc của bo cũ nhất bị xóa vĩnh viễn, và cứ thế tiếp tục. Chỉ xóa khi `result.json` đầy đủ và cả 4 ảnh ghép đều mở được; ảnh đang bị chương trình khác giữ thì lát sau thử lại. Giữ lại: thư mục kết quả và ảnh thu nhỏ trong `data\thumbs`. Bo không có kết quả thì giữ ảnh và không tính vào số 5 bo. Không đụng tới ảnh của các bo xong trước 2026-12-22. Muốn không xóa: đặt `keep_photos_boards: all`, ví dụ khi cần gom ảnh để train AI.
- **Lần chạy bị dừng:** chưa có kết quả nên máy AI sẽ cấp lại đúng số đó. Bấm **Stop** hoặc đóng app thì ảnh dở bị xóa vĩnh viễn ngay. Nếu dừng vì lỗi thì ảnh được giữ để tìm nguyên nhân, và chỉ bị xóa khi chạy lại đúng bo đó. Ảnh mà DB không xác nhận là của lần chạy bị dừng thì không bao giờ bị xóa: app từ chối bo và báo "already has photos".
- **Máy AI mô phỏng:** dùng `mock_aoi_images` và `mock_done`, nằm cạnh hai thư mục trên, cách đặt tên bên trong giống hệt. Máy AI thật không thấy chúng, và có thể xóa bất cứ lúc nào (khi đó History không còn ảnh của các lần chạy này).
- Chia sẻ cả hai thư mục cho máy AI: `images_dir` (đọc) và `results_dir` (đọc **và ghi**).
- Trên màn hình, ảnh được xoay 90° theo chiều kim đồng hồ và mặt T đảo thứ tự hàng (`view_rotate`, `view_flip_rows` trong
  `config.yaml`), vì camera lắp vuông góc với trục X. File ảnh, tên file và ảnh AI PC đọc không thay đổi.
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
| lưới | D906, D914 | PLC→PC | số cột (x) và số hàng (y), đọc trước START rồi gửi cho máy AI |
| tổng số điểm | D920 | PLC→PC | lưới = ceil(chiều X của bo / FOV) × ceil(chiều Y của bo / FOV) |
| chụp xong | M1005 | PC→PLC | 1 = đã lưu ảnh **và** đã ghi DB; app tự xóa bit này khi M1000 tắt |
| trạng thái | D1000 | PLC→PC | 0 rảnh, 1 đang chụp, 2 đang di chuyển |
| heartbeat | M1500 | hai chiều | PLC đặt 1, PC ghi 0 mỗi 0,5 s (luồng riêng) |
| trạng thái kết nối | D1800 | PLC→PC | 1 OK, 2 mất heartbeat (hiện ở tab Devices) |

Lưu ý:

- **Kích thước bo:** nhập trên HMI (`write_sizes: false`).
- **FOV:** đặt ở tab Settings, bấm Save thì ghi xuống D990 (số nguyên mm, dùng chung cho X và Y). PLC tự về 55 mỗi lần bật nguồn, nên app kiểm tra lại mỗi lần kết nối và trước mỗi bo, nếu khác thì gửi lại. App không ghi gì trước lần Save đầu tiên, và không ghi khi máy đang chạy. D990 lấy từ ladder, chưa có trong file Excel.
- **Chỉ một kết nối:** PLC chỉ nhận **một** kết nối SLMP (192.168.125.10:5000). Khi app đang chạy, công cụ khác không kết nối được vào cổng này.
- **Khi mô phỏng:** PLC mô phỏng (`sim/plc_sim.py`) dùng giao thức "app" đơn giản hơn, với địa chỉ mặc định trong `config.py`. Chạy `--sim` hoặc bật "Simulate PLC" thì dùng giao thức này.

### 5.5 Camera (`devices/ids_camera.py`)

- Hai camera IDS U3-399xCP-C (4504 × 4504, ảnh màu). App tìm camera theo số serial ghi trong `config.yaml`.
- Trigger bằng phần mềm. Mỗi điểm, 2 camera chụp song song, mất khoảng 1,4 s.
- Ảnh là PNG hoặc BMP (Settings → Camera photos), khoảng 61 MB mỗi ảnh. Hai loại giống nhau từng điểm ảnh và cùng dung lượng, nhưng BMP lưu nhanh hơn khoảng 5 lần. Tài liệu của nhóm AI cho phép cả hai: hãy so kết quả của một bo trước khi dùng BMP cho sản xuất.
- Ảnh thu nhỏ được tạo từ ảnh trong bộ nhớ, không đọc lại file.
- **Thông số camera** (phơi sáng, gain, cân bằng trắng…) lấy từ `camera_settings/<side>.cset` và được nạp lại mỗi lần mở camera. Thiếu file thì camera báo lỗi, để không bao giờ chụp với thông số không rõ.
- **Mỗi lúc chỉ một chương trình được dùng camera.** Đóng IDS peak Cockpit trước khi mở app; tắt app trước khi mở Cockpit.

### 5.6 Máy AI (`integrations/ai_pc.py`, API `windows_ipc` của nhóm AI)

| Lệnh | Khi nào |
|---|---|
| `POST /v1/stop` | P/N, mode hoặc lưới mới; bo đầu tiên sau khi mở app; Stop; lỗi; đóng app |
| `POST /v1/start {part_number, x, y, barcode_mode}` | sau `stop`, khi trạng thái là `idle` |
| `POST /v1/scan {serial}` | mỗi bo (mode `scan`); PLC chỉ chạy sau khi `status` báo đúng S/N này |
| `GET /v1/status` | trong lúc chờ, và mỗi 3 s cho đèn báo AI PC |

- **Token:** nằm trong biến môi trường `AOI_API_TOKEN` của người dùng Windows. Không ghi vào code, config hay git.
- **S/N:** luôn do app gửi, dù quét hay gõ tay, chỉ gồm chữ số (1–64). (`ai.barcode_mode: test` trong config.yaml = máy AI lấy S/N từ tên thư mục; chỉ dùng khi chạy thử cùng nhóm AI.)
- **Kết quả:** đọc từ `results_dir\{P/N}\{inspection ID}\result.json`. Sai S/N, thiếu ảnh hoặc kết luận lạ thì báo lỗi, không bao giờ tính là OK.

API chỉ đọc cho các máy khác gồm: `/api/status`, `/api/runs`, `/api/runs/<id>`, `/api/runs/<id>/result/<key>`, `/api/images/<id>/file`.

### 5.7 Auto và Manual (`simulation.py`)

- **Auto:** chạy sản xuất; quét mã là chạy bo. PLC, camera và AI PC luôn là thật. Chỉ shopfloor được phép giả lập, để thử cả quy trình khi chưa nối shopfloor thật: nhập P/N, dài, rộng một lần ở tab Run, các lần quét sau dùng lại. Thanh trên cùng hiện màu cam. Khi chạy sản xuất phải tắt đi, vì app không biết bo mới có P/N khác.
- **Manual:** để chạy thử. Settings có một công tắc cho mỗi phần; phần nào tắt công tắc thì vẫn là thiết bị thật.

| Công tắc | Khi bật |
|---|---|
| Simulate AI PC | kết quả OK/NG ngẫu nhiên; nhận mọi P/N; ảnh và kết quả nằm trong `mock_aoi_images` / `mock_done` |
| Simulate shopfloor | S/N có trong `config.yaml` (`simulated_boards`) thì app tự lấy P/N và kích thước ở đó; S/N khác thì người vận hành nhập ở tab Run |
| Simulate PLC | app đóng vai PLC; máy không chạy |
| Simulate camera | ảnh giả. Nếu dùng máy AI thật thì ảnh giả vào thư mục ảnh của máy đó |

Thay đổi có hiệu lực ngay, không cần mở lại app, nhưng không đổi được khi bo đang chạy. Thanh tiêu đề hiện màu cam các phần đang mô phỏng, và mọi kết quả kiểu này đều ghi SIMULATED ở Run và History. Nếu PLC là **thật** thì máy vẫn chuyển động, kể cả trong Manual.

---

## 6. Việc thường làm

**Đổi thông số camera:**

1. Tắt app.
2. Chỉnh thông số trong IDS peak Cockpit.
3. **Đóng Cockpit.**
4. Chạy `.venv\Scripts\python -m aoi.camtest --save-settings`.
5. Mở lại app.

Mỗi lần mở camera, log của app (`data\logs\aoi-<ngày>.log`) in ra phơi sáng và gain đã nạp, để bạn kiểm tra.

**Tìm lý do một bo bị lỗi hoặc chạy chậm:** mở `data\logs\aoi-<ngày>.log` (mỗi ngày một file). Dòng có chữ `TIMING` ghi số mili giây của từng bước tại mỗi điểm: `move` = từ lúc báo "chụp xong" tới yêu cầu chụp kế tiếp, `poll_max` = khoảng cách dài nhất giữa hai lần đọc PLC, `done_off` / `done_on` = tắt / bật M1005, `..._shot`, `..._save`, `..._thumb` = chụp, lưu file, tạo ảnh thu nhỏ; cuối bo có một dòng tổng tính bằng giây. `slow PLC` = một lệnh PLC mất hơn 0,2 s (mạng có vấn đề). File log tự xóa sau 90 ngày (chỉnh trong Settings), và khi tổng vượt 1 GB thì xóa file cũ nhất trước.

**Đổi cài đặt (Auto / Manual, FOV, thời gian chờ AI, định dạng ảnh, số ngày giữ log):** tab Settings → **Unlock** → nhập mật khẩu admin → sửa → **Save**. Mở lại app vẫn giữ nguyên. Tab tự khóa khi bạn chuyển sang tab khác hoặc sau 5 phút không sửa gì. Lần Unlock đầu tiên sẽ yêu cầu tạo mật khẩu. Nếu quên: đóng app rồi chạy `.venv\Scripts\python -m aoi --reset-admin-password`.

**Máy khác không mở được màn hình:** mở cổng 8080 trên máy AOI (chạy PowerShell bằng quyền administrator):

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
| "PLC is at point …, expected point …" | PLC không chờ chụp ảnh: M1005 bị tắt quá trễ. Tìm `slow PLC` trong log; máy AI không được cắm chung switch với PLC |
| "PLC left point … while the photos were taken" | máy di chuyển trong lúc chụp: xem chương trình PLC hoặc HMI |
| "Photos of … not deleted yet" | thiếu hoặc hỏng ảnh ghép, hoặc ảnh đang mở ở chương trình khác: app tự thử lại |
| D1800 báo LINK TIMEOUT | heartbeat không được xóa trong 3 s: app bị treo hoặc mạng bị rớt |
| 409 "Checkpoint requires x=…, y=…" | số ảnh x, y của PLC khác model AI: sửa FOV trong Settings (hoặc kích thước bo trên HMI) |
| 503 "Transport folders unavailable" | sai thư mục trong `transport_paths.json` trên máy AI: phải trỏ vào `aoi_images` và `done` của máy này |
| "AOI_API_TOKEN is not set" | đặt biến môi trường (5.6) rồi mở lại app |
| "AI PC error 404" | máy AI không có P/N này |
| "AI PC error 409" | S/N đang được xử lý, x/y khác với máy AI, hoặc sai trạng thái; phần trong [ ] là lời báo của chính máy AI |
| "No result from the AI PC" | không có kết quả trong thư mục được nêu ở `results_dir`: kiểm tra thư mục chia sẻ, quyền ghi và tên thư mục |
| "already has photos" | thư mục của lần này có ảnh không rõ nguồn gốc: kiểm tra rồi chuyển đi chỗ khác |
| "Cannot delete the photos of the stopped inspection" | ảnh đang mở ở chương trình khác: đóng lại rồi chạy lại |
| "it needs windows_ipc v3" | máy AI đang chạy bản cũ hơn |
| "AI PC is training a model" | chờ máy AI train xong |
| `ModuleNotFoundError: aoi` | phải chạy từ thư mục `aoi_app` bằng `.venv\Scripts\python` |

---

## 8. Việc còn mở

Chi tiết xem [STATUS.md](STATUS.md), mục 4. Tóm tắt:

- Chưa rõ trường nào của shopfloor chứa P/N (`integrations/shopfloor.py`).
- Bảng thanh ghi Excel còn thiếu bit START, ALL DONE và hàng/cột.
- Chưa thử chạy lại cùng S/N, Stop và P/N khác với máy AI thật; các câu còn mở nằm ở STATUS.md, mục 4.
