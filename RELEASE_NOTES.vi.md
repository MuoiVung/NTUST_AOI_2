# Ghi chú phát hành

[English](RELEASE_NOTES.md) · **Tiếng Việt**

Các thay đổi giữa từng version, mới nhất ở trên. Số version được đặt ngày 2026-12-22 cho các commit đã có; trước đó chỉ dùng
`0.1.0`. Từ nay: tăng `version` trong `pyproject.toml` và thêm một mục ở đây (cả hai ngôn ngữ).

| Version | Ngày | Commit | Tóm tắt |
|---|---|---|---|
| **0.5.0** | 2026-12-22 | commit thêm file này | Chụp nhanh hơn, máy quét, Auto với shopfloor mô phỏng, xử lý lỗi camera |
| 0.4.0 | 2026-12-22 | `49677c5` | Phát hiện điểm bị bỏ qua, log theo ngày, tự xóa ảnh cũ |
| 0.3.1 | 2026-12-21 | `80e643f` | Hiển thị ảnh đúng vị trí trên bo |
| 0.3.0 | 2026-12-21 | `0a65a09` | AI PC thật qua HTTP, Auto / Manual, cài đặt của admin |
| 0.2.0 | 2026-12-11 | `5905335`, `83446cd` | PLC và camera IDS thật, bo hoàn chỉnh đầu tiên, icon Desktop |
| 0.1.0 | 2026-12-09 | `ad90837` | Bản đầu tiên, chỉ chạy mô phỏng |

---

## 0.5.0 – 2026-12-22 (so với 0.4.0)

**Mới**

- **Ảnh BMP:** Settings → Camera photos: chọn PNG hoặc BMP. BMP lưu nhanh hơn nhiều nhưng nặng hơn (~61 MB mỗi ảnh). Mặc định là PNG.
- **Máy quét mã** (USB, hoạt động như bàn phím). Auto: quét là chạy bo. Manual: quét để điền S/N.
- **Auto với shopfloor mô phỏng**, để thử cả dây chuyền khi chưa nối shopfloor. Trong Auto, AI PC, PLC và camera luôn là thật.
- `shopfloor.simulated_boards` trong `config.yaml`: P/N và kích thước mà shopfloor mô phỏng trả về cho một S/N.

**Thay đổi**

- Ảnh xem trước được tạo từ ảnh trong bộ nhớ, không đọc lại file.
- PLC và camera kết nối riêng, camera trước; màn hình ghi rõ thiết bị nào chưa kết nối. Trước đây heartbeat có thể trễ 3,3 giây lúc khởi động.
- **S/N chỉ gồm chữ số**, dù quét hay gõ. S/N có chữ cái bị từ chối.

**Sửa lỗi**

- Camera lỗi không còn làm máy đứng chờ giữa bo: máy chạy hết lộ trình rồi app báo ERROR.
- File BMP ghi thiếu (đầy ổ đĩa) được báo lỗi.
- `/api/runs/<id>`: `side` của ảnh bị sai với bo chụp lại.

**Đo trên máy thật** (6 điểm, mỗi dòng một bo)

| Version, định dạng | Mỗi điểm | Chụp | Từ Start đến kết quả |
|---|---|---|---|
| 0.4.0, PNG | 4,1 s | 29,8 s | 42,8 s |
| 0.5.0, PNG | 3,3 s | 25,2 s | 40,0 s |
| 0.5.0, BMP | 1,9 s | 16,5 s | 28,6 s |

**Chưa xác nhận**

- Lần thử đầu, app chưa nhận ra máy quét thật; giới hạn thời gian đã được nới nhưng chưa thử lại với máy quét.
- Camera lỗi giữa bo mới chỉ được test ở chế độ mô phỏng.
- Chưa nối shopfloor thật: URL trong `config.yaml` là địa chỉ tạm.
- Cả hai bo chạy bằng 0.5.0 đều NG ở cả 12 ảnh. Ảnh chụp tốt; model AI còn phải train lại (AI team).

## 0.4.0 – 2026-12-22 (so với 0.3.1)

- Điểm bị PLC bỏ qua, hoặc máy rời đi khi đang chụp, được báo ngay. Máy chạy hết lộ trình và bo không có kết quả AI.
- Dữ liệu ảnh TOP và BOTTOM được ghi cùng nhau, hoặc không ghi gì.
- Mỗi ngày một file log, có thời gian từng bước và các lệnh PLC chậm. Số ngày giữ: Settings (mặc định 90), tối đa 1 GB.
- Ảnh gốc được giữ cho 5 bo mới nhất (`keep_photos_boards`). Kết quả, ảnh ghép và ảnh xem trước vẫn được giữ.

## 0.3.1 – 2026-12-21 (so với 0.3.0)

- Ảnh được xoay trên màn hình để các ảnh cạnh nhau khớp nhau (`view_rotate`, `view_flip_rows`). File và tên file không đổi.
- Lưới hiện đủ vị trí ngay từ ảnh đầu tiên; ảnh phóng to vừa màn hình.

## 0.3.0 – 2026-12-21 (so với 0.2.0)

- App gọi AI PC qua HTTP (`windows_ipc` v3) và đọc kết quả từ `done\{P/N}\{inspection ID}`. API cũ (AI PC tự hỏi việc) đã bỏ;
  `ai_pc_kit/` không còn dùng.
- Chụp lại cùng S/N: đánh số lượt (`_T_2` / `_B_2`, `{S/N}_2`).
- Bấm Stop hoặc đóng app sẽ xóa ảnh của bo chưa xong.
- Settings: mật khẩu admin, gửi FOV xuống PLC (D990), thời gian chờ AI, Auto / Manual với các phần mô phỏng.
- Hai bo đầu tiên với PLC, camera và AI PC thật.

## 0.2.0 – 2026-12-11 (so với 0.1.0)

- PLC thật (bảng thanh ghi Excel, M1000 / M1005), heartbeat M1500 chạy luồng riêng.
- Camera IDS thật, chụp hai camera cùng lúc; file cài đặt `camera_settings/*.cset`; công cụ test `python -m aoi.camtest`.
- Thiết kế lại màn hình Run; Abort hủy cả bo đang chờ AI.
- Icon Desktop; không cho mở app lần thứ hai.
- Bo hoàn chỉnh đầu tiên trên máy thật: 9 điểm, 18 ảnh.

## 0.1.0 – 2026-12-09

- Bản đầu tiên: một chương trình gồm PLC, camera, shopfloor, SQLite, màn hình vận hành và AI PC, tất cả đều mô phỏng.
