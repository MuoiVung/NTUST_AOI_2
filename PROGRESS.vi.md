# Tiến độ – đã làm được những gì

[English](PROGRESS.md) · **Tiếng Việt** · Cập nhật **2026-12-11**

File này dành cho người mới vào dự án. Đọc xong sẽ biết:

- hôm nay cái gì đã chạy được,
- cái gì đã thử trên máy thật,
- cái gì còn thiếu.

Muốn biết code chạy thế nào thì đọc [README.vi.md](README.vi.md). Ghi chú chi tiết dành cho người viết code (các lưu ý, việc còn mở cụ thể) nằm trong [STATUS.md](STATUS.md).

---

## 1. Tóm tắt trong 30 giây

- ✅ **App chạy trọn quy trình ở chế độ mô phỏng** (không cần phần cứng).
- ✅ **Ngày 2026-12-11 đã kiểm tra trọn một bo trên máy thật**, dùng PLC thật và cả 2 camera thật: 9 điểm, 18 ảnh, bắt tay với PLC đúng.
- ✅ App đã chạy được với **máy AI thật**: 2 bo đầu tiên ngày 2026-12-21, dùng PLC, camera và máy AI thật.
- ⏳ Còn thiếu:
  - thử với máy AI thật,
  - vài tín hiệu PLC (nhóm PLC),
  - chỉnh lại thông số camera cho tốt hơn (ánh sáng).

---

## 2. Tình trạng từng phần

Ký hiệu: ✅ xong và đã thử · 🟡 xong, cần thử hoặc chỉnh thêm · ⏳ chưa làm

| Phần | Tình trạng | Ghi chú |
|---|---|---|
| Khung app: một chương trình, cửa sổ NiceGUI + trình duyệt, SQLite | ✅ | `python -m aoi`, không Docker, không server |
| Mô phỏng mọi thứ (PLC, camera, shopfloor, máy AI) | ✅ | `AOI-simulation.bat` / `--sim` |
| Giao diện vận hành: Run / History / Devices / Settings | ✅ | tab Run làm lại ngày 2026-12-11 (xem 3.6) |
| Tra shopfloor theo S/N, hoặc tự nhập P/N và kích thước | 🟡 | chạy được với shopfloor mô phỏng; **chưa thử shopfloor thật**; cần xác nhận trường P/N |
| Cấu trúc thư mục ảnh đã thống nhất với nhóm AI | ✅ | `{P/N}_{S/N}_T\{S/N}_r1c1.png` |
| PLC thật (FX5U, SLMP) | ✅ | chạy trọn một bo ngày 2026-12-11; địa chỉ thanh ghi theo file Excel của nhóm PLC |
| Heartbeat PLC (M1500) + trạng thái kết nối (D1800) | ✅ | luồng riêng, 0,5 s một lần, hiện ở tab Devices |
| Camera IDS thật (TOP + BOTTOM) | ✅ | chụp song song khoảng 1,4 s mỗi điểm; PNG 4504×4504 |
| File thông số camera, nạp lại mỗi lần mở app | ✅ | `camera_settings/*.cset` |
| Chất lượng ảnh (phơi sáng, gain, cân bằng trắng) | 🟡 | phơi sáng 170–344 ms và gain 8–9 là quá cao; BOTTOM đang để cân bằng trắng tự động → cần chỉnh lại ánh sáng |
| Nối máy AI qua HTTP (`windows_ipc`): stop / start / scan, kết quả lấy từ `done\{P/N}\{S/N}` | ✅ | 2 bo thật đầu tiên ngày 2026-12-21 (P/N `board14_01`, 3x2, FOV 55) |
| Máy AI giả có sẵn trong app (công tắc trong Settings) | ✅ | kết quả ngẫu nhiên |
| Model AI thật | 🟡 | nằm trên máy AI (nhóm AI) |
| Thử thêm với máy AI thật | 🟡 | còn phải thử: chạy lại cùng S/N, Stop / đóng app khi đang chạy, P/N khác |
| File kết quả AI / định dạng `result.json` | ✅ | theo mẫu của nhóm AI |
| Test tự động | ✅ | `pytest`: 91 test, qua hết, toàn bộ chạy mô phỏng |
| Chép ảnh sang NAS/server, thay đổi DB trước khi chạy sản xuất | ⏳ | mới thảo luận (`docs/thao_luan/02`, `03`) |
| Đóng gói thành một file .exe | ⏳ | không bắt buộc |

---

## 3. Dòng thời gian – đã làm những gì

### 3.1 Đến 2026-12-03 – yêu cầu

- Thống nhất quy trình với nhóm phần cứng (`docs/flow-note-2026-12-03.txt`, slide trong `docs/`):
  1. PC là máy chủ điều khiển.
  2. Quét S/N, rồi lấy kích thước PCB từ shopfloor.
  3. PLC tự tính các điểm chụp và yêu cầu PC chụp ở từng điểm.
  4. Sau đó AI kiểm tra bo.

### 3.2 2026-12-09 – bản đầu tiên (mô phỏng)

- Thay repo cũ phức tạp (`NTUST_AOI`, dùng Docker và PostgreSQL) bằng **một chương trình đơn giản**.
- Làm cả quy trình thành một state machine (`core/workflow.py`), kèm:
  - client PLC SLMP,
  - PLC, camera, shopfloor và máy AI mô phỏng,
  - database SQLite,
  - giao diện vận hành,
  - API giao việc cho máy AI (kiểu "kéo": máy AI tự hỏi việc).
- Thống nhất cấu trúc thư mục ảnh với nhóm AI. Làm bộ `ai_pc_kit/` cho máy AI.
- Đưa code lên GitHub (`MuoiVung/NTUST_AOI_2`). Viết STATUS.md để máy khác, người khác làm tiếp được.

### 3.3 2026-12-11 – ghi chú thảo luận

- Thư mục `docs/thao_luan/` có 3 ghi chú:
  1. tích hợp PLC + camera,
  2. thay đổi DB trước khi chạy sản xuất,
  3. lưu ảnh lên NAS/server.

### 3.4 2026-12-11 – camera thật

- Module camera mới `devices/ids_camera.py` cho 2 camera IDS U3-399xCP-C:
  - tìm camera theo số serial,
  - chụp bằng trigger phần mềm,
  - lưu PNG đúng cấu trúc thư mục đã thống nhất.
  Module dễ thay thế: class nào có `open / close / ready / capture` là dùng được.
- Công cụ thử camera `python -m aoi.camtest`: thử camera mà không cần PLC hay giao diện.
- Khi tắt app, camera được trả về chế độ chạy tự do, nên mở IDS peak Cockpit vẫn thấy hình.
- **File thông số camera** `camera_settings/TOP.cset` và `BOTTOM.cset` lưu thông số đọc ra từ camera. Mỗi lần mở camera, app nạp lại 2 file này, nên thông số chỉnh trong Cockpit không còn mất khi camera mất điện. Cập nhật bằng lệnh `python -m aoi.camtest --save-settings`.

### 3.5 2026-12-11 – PLC thật, chạy trọn bo đầu tiên

- Đọc file Excel thanh ghi và chương trình ladder (GX Works3) của nhóm PLC. **Lấy Excel làm chuẩn**, vì ladder còn đang phát triển.
- Viết `ExcelPlcLink` cho quy trình bắt tay thật:
  - xung START ở M10,
  - yêu cầu chụp M1000, chụp xong M1005,
  - số điểm hiện tại D922, tổng số điểm D920,
  - hàng/cột tính theo đường đi zig-zag.
- Đưa heartbeat M1500 ra luồng riêng, để vẫn gửi đều trong lúc camera đang chụp. D1800 (kết nối OK hay mất kết nối) hiện ở tab Devices.
- **Kết quả: chạy trọn một bo trên máy thật.** 9 điểm, 18 ảnh thật, điểm nào cũng được xác nhận qua M1000/M1005.

### 3.6 2026-12-11 – cải tiến sau lần chạy thật

- **Chụp song song:** 2 camera chụp cùng lúc (khoảng 1,4 s mỗi điểm, trước đây khoảng 3 s). Thứ tự ở mỗi điểm: chụp → lưu file → ghi DB → rồi mới bật M1005 báo PLC.
- **Công tắc Mock AI PC:** máy AI giả có sẵn trong app, dùng khi chưa có máy AI kết nối. Đã làm nhanh hơn: khoảng 12 s mỗi bo, trước đây khoảng 75 s.
- **Sửa nút Abort:** giờ Abort hủy luôn bo đang chờ AI. Trước đây màn hình cứ đứng ở "AI checking".
- **Làm lại tab Run:**
  - phần nhập thông tin bo nằm ngang ở trên cùng,
  - dòng trạng thái ở ngay dưới,
  - 2 cột F và B, chiều cao cố định, có thanh cuộn,
  - mỗi ảnh 180×180 px.
- Tạm thời không hiển thị ảnh kết quả AI (ảnh ghép, ảnh đánh dấu lỗi) trên giao diện (quyết định ngày 2026-12-11).
- Tài liệu: README tiếng Anh và tiếng Việt, cùng file tiến độ này.

### 3.7 2026-12-21 – cách nối máy AI mới (`windows_ipc`)

- Giờ app gọi máy AI: P/N mới thì `stop` → `start`, cùng P/N thì chỉ `scan`. PLC chỉ chạy sau khi máy AI xác nhận S/N.
- Kết quả (4 ảnh ghép, OK/NG từng ảnh) lấy từ `done\{P/N}\{S/N}\` (windows_ipc v3), hiện ở tab Run và History.
- Kiểm tra lại một bo: máy AI cấp số lần (`{S/N}_2`, `_3`…); ảnh vào `_T_2` / `_B_2`, kết quả vào `{S/N}_2`. Bấm Stop hoặc đóng app thì ảnh của bo dở bị xóa ngay; nếu dừng vì lỗi thì giữ đến khi chạy lại bo đó.
- Settings: có mật khẩu admin; bấm Save thì FOV được gửi xuống PLC (D990); Auto / Manual với công tắc "Simulate" cho máy AI, shopfloor, PLC, camera và thời gian chờ AI cũng nằm ở đây. Mở lại app vẫn giữ nguyên, và bị khóa khi bo đang chạy.
- Mỗi lần kiểm tra lưu thêm những phần nào được mô phỏng, và lưới x, y. Sắp đầy ổ đĩa thì có cảnh báo.
- Hỏi Yes/No khi bấm Stop hoặc đóng app lúc AI chưa xong; đóng app thì gửi `stop`.
- Đã bỏ API cũ kiểu "máy AI tự hỏi việc"; `ai_pc_kit/` không còn dùng.

### 3.8 2026-12-22 – chụp an toàn hơn, file log, tiết kiệm ổ đĩa

- PLC bỏ qua điểm, hoặc máy di chuyển trong lúc chụp, thì app phát hiện và báo ngay; máy vẫn đi hết đường và bo đó không có kết quả AI.
- Mỗi ngày một file log, ghi thời gian từng bước; số ngày giữ log chỉnh trong Settings (90).
- Chỉ giữ ảnh gốc của 5 bo gần nhất; kết quả, ảnh ghép và ảnh thu nhỏ luôn được giữ.
- Chụp nhanh hơn: ảnh thu nhỏ tạo từ bộ nhớ; có thể lưu ảnh BMP (chọn trong Settings; đã thử với máy AI: 1,9 s mỗi điểm thay vì 4,1 s).
- Auto chạy được với shopfloor giả lập (nhập P/N và kích thước một lần).
- Máy quét mã: Auto tự chạy bo, Manual chỉ điền S/N; S/N chỉ gồm chữ số.
- Camera lỗi giữa bo không còn làm máy đứng chờ; PLC và từng camera hiện trạng thái riêng.
- Bo thật đầu tiên với bản mới ngày 2026-12-22 (3x2, NG, không báo lỗi nhầm); phần giữ 5 bo mới test ở chế độ mô phỏng.

---

## 4. Việc chưa xong – ai làm

| Việc | Ai làm | Nằm ở đâu trong code |
|---|---|---|
| Trả lời các câu hỏi còn mở về AI (STATUS.md, mục 4) | nhóm AI | `integrations/ai_pc.py`, `storage.py` |
| Chạy lại cùng S/N, Stop và P/N khác với máy AI thật; S/N có chữ | nhóm AOI + nhóm AI | README 5.6 |
| Thêm bit START, ALL DONE, hàng/cột vào file Excel thanh ghi; hoàn thiện ladder | nhóm PLC | `config.yaml`, `ExcelPlcLink` |
| Cải thiện ánh sáng, rồi cố định phơi sáng / gain / cân bằng trắng | nhóm phần cứng + AOI | `camera_settings/`, mục 5.5 trong README |
| Xác nhận trường nào của shopfloor chứa P/N; thử shopfloor thật | nhóm AOI + IT | `integrations/shopfloor.py` |
| Thay đổi DB trước khi chạy sản xuất, chép ảnh sang NAS/server | nhóm AOI | `docs/thao_luan/02`, `03` |
| Đọc S/N bằng camera (barcode), đóng gói .exe | làm sau / không bắt buộc | – |

Những giới hạn cần biết:

- Nút **Stop** (trước là "Abort") không dừng chuyển động của PLC. Muốn dừng máy thì dùng HMI hoặc nút dừng khẩn.
- PLC chỉ nhận **một** kết nối. Khi app đang chạy, công cụ khác không kết nối vào PLC được.
- Mỗi lúc chỉ **một chương trình** được dùng camera: đóng IDS peak Cockpit trước khi mở app.

---

## 5. Giữ file này luôn mới

Mỗi khi làm xong một phần việc: thêm một dòng vào mục 3, và cập nhật các bảng ở mục 2 và mục 4.
Sửa **cả hai** file `PROGRESS.md` và `PROGRESS.vi.md`, và cập nhật luôn [STATUS.md](STATUS.md).
