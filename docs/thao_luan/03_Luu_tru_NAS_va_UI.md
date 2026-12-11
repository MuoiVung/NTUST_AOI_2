# 03 – Lưu trữ ảnh sang NAS / server và các chức năng mới trên giao diện

Repo: `NTUST_AOI_2`. Tài liệu này chỉ dùng để thảo luận: **chưa sửa gì trong repo**.

## 0. Hiện trạng

- Ảnh chỉ nằm trên máy AOI: `images_dir` trong `config.yaml`
  (`%USERPROFILE%\Desktop\AIPC_IPC_Testing\aoi_images`).
- **Chưa có** trang cấu hình lưu trữ, **chưa có** chức năng chép ảnh sang nơi khác.
  Tab Settings hiện chỉ có FOV và nút ping shopfloor.
- Hệ thống cũ dùng MinIO trên một máy khác. Hệ thống lưu trữ mới (NAS hay server) **chưa biết là gì**.
- Phạm vi lần này: **chỉ chép, chưa xoá** ảnh trên máy AOI. Xoá để làm sau, thành một tuỳ chọn riêng.

## 1. Mục tiêu

Khi có NAS hoặc server, người dùng **chỉ cần cấu hình trên giao diện** (và làm một vài bước cài đặt trên Windows),
không phải sửa code:
- chọn nơi lưu (đích);
- bật/tắt việc chép;
- chọn chép những bo cũ hơn bao nhiêu ngày, và chạy lúc mấy giờ.

Ràng buộc (CLAUDE.md): **không thêm chương trình, server hay dịch vụ mới.** Việc chép chạy ngay trong app,
trên một thread nền riêng, không đụng tới thread điều khiển PLC/camera.

## 2. Giải pháp: chép tới một "đích" có thể thay đổi

```
src/aoi/archive.py
   ArchiveTarget (giao diện chung: test(), copy_folder(), exists())
     ├─ FolderTarget   thư mục thường / Windows share / ổ đĩa map / ổ cứng gắn ngoài    ← LÀM TRƯỚC
     └─ S3Target       MinIO / S3 / NAS có S3                                         ← thêm sau nếu cần
   Archiver (thread nền): tới giờ → chọn bo đủ điều kiện → chép → kiểm tra → ghi DB
```

| Loại đích | Dùng cho | Người dùng phải làm gì |
|---|---|---|
| **Thư mục / Windows share (SMB)** | NAS Synology/QNAP (đều hỗ trợ SMB), máy server có thư mục share, ổ cứng gắn ngoài | Tạo share trên NAS; lưu mật khẩu một lần trên Windows (bước 5); dán đường dẫn `\\NAS\aoi_archive` vào giao diện |
| **S3 / MinIO** | Giống hệ thống cũ, hoặc NAS cài MinIO | Nhập endpoint, bucket, access key / secret key vào giao diện. Cần thêm thư viện `boto3` |

**Vì sao làm loại thư mục trước:**
- Gần như mọi NAS và máy chủ Windows đều mở được SMB, nên một loại đích đã phủ hầu hết trường hợp.
- Không cần thêm thư viện, không cần lưu mật khẩu trong app (Windows giữ hộ).
- Thử được ngay hôm nay bằng một thư mục khác trên chính máy, hoặc một thư mục share trên máy AI.

## 3. Quy tắc chép

**Bo đủ điều kiện để chép:**
- `runs.status = DONE` (đã có kết quả AI đầy đủ, 5 file trong `_RESULT`). Có thể bật thêm tuỳ chọn chép cả bo `ERROR`.
- Cũ hơn **N ngày** (tính từ `finished_at`). N = 0 nghĩa là chép ngay sau khi có kết quả.
- `runs.archived_at` còn rỗng (chưa chép).

**Cấu trúc trên đích:**

```
<đích>\
  {machine_id}\                     ví dụ AOI-01 (phân biệt khi nhiều máy dùng chung NAS)
    {năm-tháng}\                    ví dụ 2026-12 (tránh một thư mục chứa hàng chục nghìn bo)
      {P/N}_{S/N}\                  nguyên thư mục của bo: _F, _B, _RESULT
```

**Cách chép an toàn:**
1. Chép vào thư mục tạm `{P/N}_{S/N}.partial` trên đích.
2. Kiểm tra số file và dung lượng từng file khớp với bản gốc.
3. Đổi tên thành `{P/N}_{S/N}`. Người khác mở NAS sẽ không bao giờ thấy thư mục chép dở.
4. Ghi `archived_at`, `archive_path` vào DB; ghi một dòng vào `event_log`.
5. Lỗi (mất mạng, hết chỗ) thì ghi `archive_error`, bỏ qua bo đó; lần chạy sau thử lại.
6. Chép xong bo nào ghi DB bo đó. Tắt app giữa chừng thì lần sau chạy tiếp, không chép lại từ đầu.

**Không làm chậm sản xuất:**
- Mặc định chạy ngoài giờ (ví dụ 22:00).
- Nếu workflow đang chụp (trạng thái khác IDLE) thì tạm dừng giữa hai bo.
- Chép từng file một, không chép song song nhiều luồng.

## 4. Giao diện: tab Settings → mục "Lưu trữ ảnh"

| Trường | Kiểu | Mặc định | Ý nghĩa |
|---|---|---|---|
| Bật chép ảnh | công tắc | Tắt | Tắt thì không chép gì |
| Loại đích | chọn: Thư mục/Share, S3/MinIO | Thư mục/Share | S3 hiện sau khi làm `S3Target` |
| Đường dẫn đích | ô nhập | rỗng | Ví dụ `\\NAS\aoi_archive` hoặc `Z:\aoi_archive` |
| (S3) Endpoint, bucket, access key, secret key | ô nhập | rỗng | Chỉ hiện khi chọn S3 |
| Chép bo cũ hơn | số ngày | 1 | 0 = chép ngay khi bo có kết quả |
| Giờ chạy hằng ngày | giờ:phút | 22:00 | Chạy một lần mỗi ngày vào giờ này |
| Chép cả bo lỗi (ERROR) | công tắc | Tắt | Bo lỗi thường cũng cần giữ để xem lại |
| Nút **Kiểm tra kết nối** | nút | — | Thử tạo, ghi, đọc rồi xoá một file nhỏ trên đích. Báo rõ: được / không truy cập được / không có quyền ghi |
| Nút **Chạy ngay** | nút | — | Chép ngay, không chờ tới giờ |
| Nút **Lưu** | nút | — | Ghi cấu hình vào bảng `settings` |

**Khu vực trạng thái (ngay dưới cấu hình):**
- Lần chạy gần nhất: thời điểm, số bo đã chép, tổng GB, số bo lỗi.
- Số bo đang chờ chép và dung lượng ước tính.
- Dung lượng ổ đĩa còn trống trên máy AOI (cảnh báo màu khi dưới 15%).
- Lỗi gần nhất (nếu có).

**Ở tab History và trong cửa sổ chi tiết của một bo:**
- Thêm cột "Lưu trữ": ✔ đã chép / chờ / lỗi.
- Hiện đường dẫn trên NAS.

## 5. Cài đặt khi có NAS / server (các bước cho người dùng)

**NAS hoặc server Windows (SMB):**
1. Trên NAS: tạo thư mục share, ví dụ `aoi_archive`. Tạo tài khoản có quyền **đọc/ghi**.
2. Trên máy AOI, mở Command Prompt và lưu mật khẩu **một lần** vào Windows:
   ```
   cmdkey /add:NAS_IP_HOẶC_TÊN /user:TÀI_KHOẢN /pass:MẬT_KHẨU
   ```
   (Hoặc map ổ đĩa có tích "Reconnect at sign-in".)
3. Mở File Explorer, gõ `\\NAS_IP\aoi_archive` để chắc chắn vào được.
4. Trong app: Settings → Lưu trữ ảnh → dán đường dẫn → **Kiểm tra kết nối** → bật → **Lưu**.

**MinIO / S3 (nếu chọn sau này):**
1. Tạo bucket, tạo access key có quyền ghi bucket đó.
2. Trong app: chọn S3 → nhập endpoint, bucket, access key, secret key → Kiểm tra kết nối → bật → Lưu.

## 6. Chức năng mới khác cho giao diện (gom từ các file 01, 02)

| Chức năng | Ở đâu | Ý nghĩa | Phụ thuộc |
|---|---|---|---|
| Mục "Lưu trữ ảnh" | Settings | Như mục 4 | File này |
| Cột "Lưu trữ" | History | Biết bo nào đã chép sang NAS | C5–C7 (file 02) |
| Hiển thị mã alarm PLC và nội dung lỗi | Run, History | Người vận hành biết vì sao máy dừng | Bảng thanh ghi mới (file 01) |
| Tiến độ % và trạng thái kết nối từ PLC | Header / Devices | Thấy PLC đang ở đâu, kết nối có ổn không | D925, D1800 (file 01) |
| Thông tin camera (model, serial, đang mở hay không) | Devices | Kiểm tra nhanh camera thật | Adapter camera (file 01) |
| Nút "Gửi lại cho AI" | Chi tiết một bo | Chạy lại AI khi AI lỗi hoặc có model mới | C1, C3 (file 02) |
| Trạng thái `CAPTURED` / `AI_RUNNING` | Run, History | Biết bo đang chờ AI hay AI đang chạy | B5 (file 02) |
| Thời gian chụp / thời gian AI | Chi tiết một bo | Đo năng suất máy | C4 (file 02) |
| Cảnh báo ổ đĩa sắp đầy | Header | Tránh dừng máy vì hết chỗ | File này |

## 7. Thay đổi trong code (dự kiến)

| File | Thay đổi |
|---|---|
| `src/aoi/archive.py` (mới) | `ArchiveTarget`, `FolderTarget`, `Archiver` (thread nền, lịch chạy, chép an toàn) |
| `src/aoi/db.py` | Cột `archived_at`, `archive_path`, `archive_error` trong `runs`; các hàm chọn bo cần chép và ghi kết quả chép |
| `src/aoi/storage.py` | Hàm tạo đường dẫn trên đích (`{machine_id}\{năm-tháng}\{P/N}_{S/N}`); mọi quy tắc đặt tên vẫn chỉ ở file này |
| `src/aoi/ui.py` | Mục "Lưu trữ ảnh", cột trong History, cảnh báo ổ đĩa |
| `src/aoi/app.py` | Khởi động / dừng `Archiver` cùng app |
| `config.yaml` | Không cần thêm gì bắt buộc (cấu hình nằm ở `settings`, chỉnh trên giao diện) |
| `tests/test_archive.py` (mới) | Dùng một thư mục tạm làm "NAS" |

## 8. Checklist

- [ ] **Chốt thiết kế trong tài liệu này.**
- [ ] **Thêm cột lưu trữ vào DB** (C5–C7 trong file 02).
  *Ý nghĩa:* biết bo nào đã chép, ở đâu, lỗi gì.
- [ ] **Viết `FolderTarget` và chép an toàn** (`.partial` → kiểm tra → đổi tên).
  *Ý nghĩa:* trên NAS không bao giờ có thư mục chép dở; mất mạng giữa chừng không hỏng dữ liệu.
- [ ] **Viết `Archiver`:** chạy theo giờ đặt, chọn bo theo điều kiện, nhường khi máy đang chụp.
  *Ý nghĩa:* chép tự động, không làm chậm sản xuất.
- [ ] **Giao diện:** mục "Lưu trữ ảnh" (cấu hình, Kiểm tra kết nối, Chạy ngay, trạng thái), cột trong History,
  cảnh báo ổ đĩa.
  *Ý nghĩa:* cấu hình và theo dõi hoàn toàn trên giao diện.
- [ ] **Test giả lập:** thư mục tạm làm đích; thử các trường hợp mất kết nối giữa chừng, đích không có quyền ghi,
  chạy lại sau khi app tắt.
  *Ý nghĩa:* chạy đúng trước khi có NAS thật.
- [ ] **Thử thật bằng một thư mục share có sẵn** (ví dụ trên máy AI) để kiểm tra phần SMB và `cmdkey`.
- [ ] **Viết hướng dẫn cài đặt** (mục 5) vào README.
- [ ] **Cập nhật STATUS.md.**
- [ ] (Sau) **`S3Target`** nếu hệ thống lưu trữ là MinIO/S3.
- [ ] (Sau) **Tuỳ chọn xoá ảnh trên máy AOI sau khi đã chép và kiểm tra**, có số ngày giữ lại riêng.

## 9. Câu hỏi

- [ ] **Q-LT1.** Hệ thống lưu trữ sẽ là gì: NAS (hãng nào), máy server Windows, hay MinIO như trước? Dùng SMB hay S3?
- [ ] **Q-LT2.** Giữ ảnh trên máy AOI bao lâu thì chép? Chạy lúc mấy giờ (ngoài giờ sản xuất là mấy giờ)?
- [ ] **Q-LT3.** Có chép cả bo lỗi (ERROR / ABORTED) không?
- [ ] **Q-LT4.** Máy AOI và NAS có cùng mạng không? Băng thông bao nhiêu (1 Gbps)?
  (Ví dụ 240 GB/ngày qua 1 Gbps mất khoảng 35–40 phút.)
- [ ] **Q-LT5.** Sau này có nhiều máy AOI cùng chép về một NAS không?
- [ ] **Q-LT6.** Có ai cần xem ảnh trên NAS từ giao diện app không (mở ảnh của bo đã bị xoá khỏi máy AOI),
  hay chỉ cần lưu trữ?
