# 02 – Thay đổi cơ sở dữ liệu (SQLite)

Repo: `NTUST_AOI_2`. Tài liệu này chỉ dùng để thảo luận: **chưa sửa gì trong repo**.
Đối chiếu từ: `src/aoi/db.py`, `core/workflow.py`, `api.py`, `storage.py`, `ui.py`.

Đã chốt: **không thêm tên người vận hành.**

## 0. Cách làm

- DB hiện mới chỉ có dữ liệu giả lập (`data_sim/`), chưa có dữ liệu sản xuất.
- Cơ chế migration hiện có (`Store._add_missing_columns`) **chỉ thêm được cột**, không đổi tên, không xoá,
  không đổi ràng buộc được.
- → **Sửa tất cả một lần, trước khi chạy sản xuất.** Xoá file `.db` giả lập cũ, app tự tạo lại theo cấu trúc mới.
  Sau này chỉ thêm cột mới (cơ chế cũ làm được).
- Mọi thay đổi bảng chỉ nằm trong `db.py` (quy tắc trong CLAUDE.md). Những file dùng các trường này cũng phải sửa theo:
  `workflow.py`, `api.py`, `ui.py`, `sim/ai_sim.py`, `tests/`.

## 1. Hiện trạng: 5 bảng

| Bảng | Mỗi dòng là | Ghi chú |
|---|---|---|
| `runs` | Một lần kiểm một bo | Thông tin bo, trạng thái, kết luận OK/NG, thư mục ảnh |
| `images` | Một ảnh nhỏ | Mặt, hàng/cột, đường dẫn, OK/NG của ảnh, danh sách lỗi |
| `ai_jobs` | Một việc giao cho máy AI | Trạng thái, máy AI nhận, số lần thử, `result.json` nguyên văn |
| `settings` | Cặp key/value | Hiện chỉ có `fov_x_mm`, `fov_y_mm` |
| `event_log` | Một dòng nhật ký | Thời gian, mức, nguồn, nội dung, run liên quan |

---

## 2. Xoá hoặc gộp (thừa, trùng, không dùng)

| # | Bảng.trường | Hiện tại | Đổi thành | Tại sao |
|---|---|---|---|---|
| A1 | `runs.run_code` | Luôn bằng `runs.folder` (`workflow.py`: `run_code = folder`). Có ràng buộc unique | **Xoá.** Chuyển ràng buộc unique sang `runs.folder` | Hai cột luôn giống nhau. Giữ cả hai thì lâu dần sẽ có người chỉ cập nhật một cột |
| A2 | `runs.status` = `CAPTURED` | Có trong chú thích, code không bao giờ gán | **Dùng thật** (xem B5) hoặc xoá khỏi chú thích | Chú thích ghi trạng thái không tồn tại làm người đọc hiểu sai |
| A3 | `ai_jobs.folder_path` | Lưu cứng đường dẫn UNC lúc tạo việc, ví dụ `\\DESKTOP-TK5JKKE\AIPC_IPC_Testing\aoi_images\...` | **Xoá.** Khi cần thì tính từ `runs.folder` + `ai.shared_images_root` (API đã làm vậy cho `folders` và `result_folder`) | Đổi tên máy, IP hoặc tên share là giá trị đã lưu bị sai. Lưu một thứ tính lại được là tự tạo ra nguồn sai lệch |
| A4 | `images.thumb_rel_path` | Luôn bằng `rel_path` đổi đuôi sang `.jpg` | **Có thể xoá** (ưu tiên thấp), tính khi cần trong `storage.py` | Trùng thông tin. Giữ lại cũng không hại nhiều |
| A5 | Lỗi AI trong `ai_jobs.result_json` | Khi máy AI báo fail, `result_json` = `{"error": "..."}`, trộn với chỗ chứa kết quả | **Tách ra** cột mới `ai_jobs.error` (xem C3). `result_json` chỉ chứa kết quả thật | Một cột mang hai nghĩa thì phải đoán. Muốn lọc các việc AI lỗi rất khó |

## 3. Đổi tên hoặc đổi giá trị (chưa thống nhất)

| # | Bảng.trường | Hiện tại | Đổi thành | Ý nghĩa trường | Tại sao |
|---|---|---|---|---|---|
| B1 | `images.side` | `TOP` / `BOTTOM` | `F` / `B` | Ảnh thuộc mặt trước hay mặt sau | Thư mục (`_F`, `_B`), `result.json`, API, AI đều dùng F/B. Hiện khi ghi kết quả AI, code phải tách F/B từ tên thư mục thay vì đọc cột này. Thống nhất thì đọc thẳng cột |
| B2 | `images.row`, `images.col` | Đếm từ **0** | Đếm từ **1** | Vị trí ô chụp trên bo | Tên file (`r1c1`), API, giao diện đều đếm từ 1; code đang tự `+1` ở nhiều chỗ. Mở DB ra xem rất dễ lệch một ô |
| B3 | `runs.pcb_length_mm`, `runs.pcb_width_mm` | length / width | `board_x_mm`, `board_y_mm` | Kích thước bo theo trục X và Y, PC gửi xuống PLC | Bảng thanh ghi PLC dùng X/Y. FOV đã dùng `fov_x_mm`, `fov_y_mm`. Đặt theo X/Y thì không ai phải đoán length ứng với trục nào |
| B4 | Giá trị trạng thái (`runs.status`, `ai_jobs.status`, `result`) | Chuỗi viết tay rải ở `workflow.py`, `api.py`, `db.py` | Gom thành hằng số / Enum trong `db.py` | Danh sách trạng thái hợp lệ | Một chỗ duy nhất để tra; gõ sai một chữ là lỗi im lặng, rất khó tìm |
| B5 | `runs.status` | `RUNNING → AI_PENDING → DONE` (+ `ERROR`, `ABORTED`) | `RUNNING → CAPTURED → AI_RUNNING → DONE` (+ `ERROR`, `ABORTED`) | Bo đang ở bước nào | Hiện `AI_PENDING` gộp cả "đang chờ máy AI" lẫn "máy AI đang chạy". Tách ra thì nhìn là biết bo kẹt ở bước nào (xem bảng trạng thái ở mục 6) |
| B6 | `runs.p_no`, `runs.m_no`, `runs.model` | Tên lấy theo trường của shopfloor (`P_NO`, `M_NO`, `SemiModel`) | **Giữ tên cột.** Thêm bảng thuật ngữ trong README; nhãn giao diện dùng thống nhất "P/N", "M/O", "Model" | P/N = mã sản phẩm (đặt tên thư mục); M_NO = số lệnh sản xuất; model = tên bo | Đổi tên cột lợi ít mà tốn công. Vấn đề thật là chưa có chỗ giải thích nghĩa |

## 4. Thêm mới

| # | Bảng.trường | Kiểu | Ý nghĩa / dùng để làm gì | Tại sao cần |
|---|---|---|---|---|
| C1 | `ai_jobs.run_id`: **bỏ unique** | — | Cho phép một bo có nhiều việc AI (lần 1, lần 2…). Việc mới nhất là kết quả hiện hành | Chạy lại AI khi có model mới, hoặc khi nghi kết quả sai. Hiện không làm được vì mỗi run chỉ có đúng 1 việc |
| C2 | `runs.machine_id` | chuỗi | Máy AOI nào chụp bo này (lấy từ `machine_id` trong `config.yaml`) | Khi ảnh và dữ liệu của nhiều máy đổ về chung một NAS/server, cần biết bo nào của máy nào |
| C3 | `ai_jobs.error` | text | Nội dung lỗi khi máy AI báo `/fail` | Tách khỏi `result_json` (A5); giao diện hiện được lý do AI lỗi |
| C4 | `runs.captured_at` | thời gian | Lúc PLC báo xong toàn bộ (ALL DONE) và đã kiểm đủ ảnh | Tính được: thời gian chụp = `captured_at - created_at`; thời gian chờ và chạy AI = `finished_at - captured_at` |
| C5 | `runs.archived_at` | thời gian, rỗng được | Lúc thư mục ảnh của bo đã chép xong sang NAS/server | Cho chức năng lưu trữ (file `03_Luu_tru_NAS_va_UI.md`): biết bo nào đã chép, không chép lại |
| C6 | `runs.archive_path` | chuỗi | Đường dẫn của bo trên NAS/server | Mở hoặc tải lại ảnh từ kho lưu trữ khi cần |
| C7 | `runs.archive_error` | text | Lỗi của lần chép gần nhất (mất mạng, hết chỗ…) | Hiển thị trên giao diện, lần sau thử lại |
| C8 | `settings`: thêm các key `archive_*` | key/value | Bật/tắt, đích, số ngày, giờ chạy… (chi tiết trong file 03) | Cấu hình lưu trữ chỉnh trên giao diện, không cần sửa file |
| C9 | `runs.alarm_code` | số, rỗng được | Mã alarm PLC gửi lên khi bo bị dừng vì lỗi PLC | Truy vết lỗi máy, gắn với bảng thanh ghi mới (file 01, D1001) |

## 5. Giữ nguyên (đã rõ ràng)

| Bảng.trường | Lý do giữ |
|---|---|
| `images.point_index` | Thứ tự điểm do PLC gửi. Cần nếu PLC đi zig-zag (khi đó thứ tự chụp khác hàng/cột) |
| `images.width`, `images.height` | Rẻ, hữu ích khi đổi độ phân giải hoặc nén ảnh |
| `images.result`, `images.defects_json` | Hiển thị ô nào NG và khung lỗi trên giao diện |
| `ai_jobs.result_json` | Giữ nguyên văn `result.json` để đối chiếu với nhóm AI |
| `ai_jobs.attempts`, `worker`, `taken_at`, `finished_at`, `model_version` | Theo dõi máy AI, thời gian xử lý, phiên bản model |
| `settings` (key/value) | Đơn giản, thêm cấu hình mới không phải đổi bảng |
| `event_log` | Đủ dùng cho nhật ký |

## 6. Bảng trạng thái sau khi sửa

**`runs.status`**

| Trạng thái | Nghĩa | Ai đặt |
|---|---|---|
| `RUNNING` | Đang chụp (PLC đang chạy) | Workflow, lúc bắt đầu bo |
| `CAPTURED` | Đã chụp đủ ảnh, đã tạo việc AI, chờ máy AI nhận | Workflow, sau ALL DONE và kiểm đủ ảnh |
| `AI_RUNNING` | Máy AI đã nhận việc, đang xử lý | API, khi máy AI gọi `/jobs/next` |
| `DONE` | Có kết quả OK/NG | API, khi máy AI gọi `/done` hợp lệ |
| `ERROR` | Lỗi (PLC, camera, thiếu ảnh, AI fail) — lý do trong `error` | Workflow / API |
| `ABORTED` | Người vận hành huỷ, hoặc app bị tắt giữa chừng | Workflow |

**`ai_jobs.status`**: `PENDING → IN_PROGRESS → DONE` hoặc `FAILED` (giữ như cũ).

## 7. Checklist

- [ ] **Chốt danh sách thay đổi trong tài liệu này với team.**
  *Ý nghĩa:* chỉ sửa cấu trúc DB một lần.
- [ ] **A1–A5:** xoá hoặc gộp các trường thừa.
  *Ý nghĩa:* mỗi thông tin chỉ lưu một nơi, không lệch nhau.
- [ ] **B1–B5:** đổi tên / giá trị, gom trạng thái về hằng số trong `db.py`.
  *Ý nghĩa:* DB, thư mục, API, PLC dùng chung một cách gọi.
- [ ] **B6:** viết bảng thuật ngữ (P/N, M_NO, model, F/B, FOV, X/Y) vào README.
  *Ý nghĩa:* người mới đọc là hiểu.
- [ ] **C1–C9:** thêm các trường mới.
  *Ý nghĩa:* chạy lại AI, phân biệt nhiều máy, lưu trữ NAS, đo thời gian, truy vết alarm.
- [ ] **Sửa theo ở các file dùng DB:** `workflow.py`, `api.py` (giữ nguyên dạng JSON trả cho máy AI; vẫn trả hàng/cột
  đếm từ 1 như cũ), `ui.py`, `sim/ai_sim.py`.
  *Ý nghĩa:* đổi DB không được làm thay đổi hợp đồng với máy AI.
- [ ] **Cập nhật test và chạy `pytest` cho đến khi tất cả pass.**
- [ ] **Xoá `data_sim/` (DB giả lập cũ)**, chạy `--sim --browser` để kiểm DB mới được tạo đúng.
- [ ] **Cập nhật STATUS.md.**

## 8. Câu hỏi

- [ ] **Q-DB1.** Có cần chạy lại AI cho bo cũ không (quyết định C1)?
- [ ] **Q-DB2.** Sau này có nhiều máy AOI dùng chung một NAS/server không (quyết định C2)?
- [ ] **Q-DB3.** Trường nào trong shopfloor là P/N (hiện đang dùng `P_NO`)?
