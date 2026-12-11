# 01 – Tích hợp PLC và camera (kèm nén ảnh)

Repo: `NTUST_AOI_2`. Tài liệu này chỉ dùng để thảo luận: **chưa sửa gì trong repo**.
Đối chiếu từ: `config.yaml`, `src/aoi/devices/plc.py`, `src/aoi/devices/camera.py`, `src/aoi/core/workflow.py`
và `docs/PLC_Register_Map.xlsx` (bản của nhóm PLC).

## 0. Đã chốt

- **PC gửi kích thước bo (X, Y) và FOV (X, Y) xuống PLC.** PLC tự tính lưới điểm chụp.
- Chương trình ladder trong PLC là việc của **nhóm PLC**. Phía mình chỉ lo phần **PC**: đọc/ghi thanh ghi
  qua SLMP và quy trình bắt tay (`devices/plc.py`, `core/workflow.py`).
- Code điều khiển camera do **một người khác** viết. Phía mình nối code đó vào app (và hỗ trợ viết nếu cần).

---

## PHẦN A – PLC

### A1. Hiện trạng: code PC và file Excel của PLC đang lệch nhau

| Chức năng | Code PC đang dùng (`config.yaml`) | File Excel của PLC | Đánh giá |
|---|---|---|---|
| S/N | D4000 (32-bit, PC ghi) | D4000, đọc/ghi | ✅ Khớp |
| Kích thước bo X / Y | D4002 / D4004, PC ghi | D900 / D908, **PC chỉ đọc** | ❌ Trái với quyết định đã chốt → nhóm PLC phải đổi |
| FOV X / Y | D4006 / D4008, PC ghi | D902 / D910, **PC chỉ đọc** | ❌ Như trên |
| START (PC bắt đầu một bo) | M1100 | Không có (M1000 "PC Capture Enable" chưa rõ nghĩa) | ❌ Thiếu |
| Yêu cầu chụp một điểm | D1000 = 1 | D1000: K1 = "Capturing", và/hoặc M1000 | ⚠️ Chưa rõ |
| Đang di chuyển | D1000 = 2 | D1000: K2 = Camera Moving | ✅ Khớp |
| Xong toàn bộ (ALL DONE) | D1000 = 3 | Không có | ❌ Thiếu |
| Chỉ số / hàng / cột điểm | D1001 / D1002 / D1003 | Không có (chỉ có D922 = số điểm đã chụp) | ❌ Thiếu |
| Tổng số điểm | D1004 | D920 | ⚠️ Chỉ cần đổi địa chỉ |
| Tiến độ % | Không | D925 | Thêm để hiển thị |
| PC báo chụp xong | M1001 | M1005 (PLC tự xoá sau khi nhận) | ⚠️ Chỉ cần đổi địa chỉ |
| Heartbeat | M1500, PC ghi 0 mỗi 0,5 s | M1500: PLC bật 1, PC xoá về 0, quá 3 s là báo lỗi | ✅ Khớp |
| Trạng thái kết nối | Không | D1800: K1 bình thường, K2 timeout | Thêm để hiển thị |
| Alarm của PLC | Không | Không | ❌ Cả hai bên thiếu |
| PC báo lỗi cho PLC | Không | Không | ❌ Cả hai bên thiếu |

### A2. Bảng thanh ghi đề xuất (mang đi họp với nhóm PLC)

Nguyên tắc:
- **Mỗi thanh ghi chỉ một bên được ghi.** Tránh hai bên cùng ghi đè lên nhau.
- **Bắt tay bằng bit:** một bên bật, bên kia xác nhận rồi xoá. Mỗi bước đều biết chắc bên kia đã nhận.
- **Số 32-bit:** word thấp ở địa chỉ nhỏ. **Đơn vị chiều dài: 0,01 mm** (40 mm → 4000).
- Theo quy tắc trong file Excel, địa chỉ dưới 1000 là PC chỉ đọc. Vì vậy những gì PC ghi (kích thước, FOV)
  phải nằm từ 1000 trở lên. Đề xuất đặt ở vùng D4000. Nếu HMI muốn hiển thị, PLC có thể tự chép sang D900–D910.

**PC ghi → PLC đọc**

| Thanh ghi | Tên | Kiểu | Ý nghĩa |
|---|---|---|---|
| D4000–D4001 | S/N | 32-bit | S/N dạng số của bo đang kiểm (S/N có chữ thì PC ghi 0) |
| D4002–D4003 | Board X | 32-bit, 0,01 mm | Chiều dài bo theo trục X, lấy từ shopfloor (hoặc nhập tay) |
| D4004–D4005 | Board Y | 32-bit, 0,01 mm | Chiều rộng bo theo trục Y |
| D4006–D4007 | FOV X | 32-bit, 0,01 mm | Vùng camera nhìn thấy theo X, lấy từ Settings của app |
| D4008–D4009 | FOV Y | 32-bit, 0,01 mm | Vùng camera nhìn thấy theo Y |
| M1100 | START | bit | PC bật sau khi đã ghi đủ tham số. PC tắt khi bo xong hoặc khi huỷ |
| M1005 | CAPTURE_DONE | bit | PC bật khi đã lưu xong ảnh của điểm hiện tại. PLC xoá sau khi nhận |
| M1006 | PC_ERROR | bit | PC báo lỗi (camera hỏng, không lưu được ảnh) → PLC dừng và về gốc |
| M1500 | HEARTBEAT | bit | PLC bật 1, PC xoá về 0 (giữ như Excel) |

**PLC ghi → PC đọc**

| Thanh ghi | Tên | Kiểu | Ý nghĩa |
|---|---|---|---|
| D1000 | STATUS | word | 0 không chạy · 1 **đã tới điểm, chờ PC chụp** · 2 đang di chuyển · **3 xong toàn bộ, đã về gốc** · **9 alarm** |
| D1001 | ALARM_CODE | word | Mã lỗi khi STATUS = 9 (nhóm PLC cấp danh sách mã) |
| D920–D921 | TOTAL_POINTS | 32-bit | Tổng số điểm chụp PLC đã tính (giữ như Excel) |
| D922–D923 | DONE_POINTS | 32-bit | Số điểm đã chụp xong (giữ như Excel) |
| D925 | PROGRESS | word, % | Tiến độ (giữ như Excel, chỉ để hiển thị) |
| D930 | POINT_INDEX | word, đếm từ 1 | Thứ tự điểm hiện tại. **PC dùng nó để không chụp trùng một điểm hai lần** |
| D931 | POINT_ROW | word, đếm từ 1 | Hàng của điểm hiện tại, dùng để đặt tên file `r{hàng}c{cột}` |
| D932 | POINT_COL | word, đếm từ 1 | Cột của điểm hiện tại |
| D1800 | LINK_STATUS | word | 1 bình thường, 2 timeout (giữ như Excel, chỉ để hiển thị) |

> Địa chỉ D930–D932 chỉ là gợi ý; nhóm PLC chọn địa chỉ nào cũng được, phía PC chỉ việc sửa `config.yaml`.
> Ý nghĩa của M1000 ("PC Capture Enable") trong Excel cần hỏi lại. Đề xuất bỏ, hoặc dùng làm bản sao của STATUS = 1.

### A3. Trình tự bắt tay của một bo

```
1. PC : ghi S/N, Board X/Y, FOV X/Y               → bật M1100 (START)
2. PLC: đọc tham số, tính lưới, TOTAL = n, DONE = 0, STATUS = 2
3. Lặp lại cho từng điểm:
     PLC: tới điểm → ghi POINT_INDEX / ROW / COL → STATUS = 1
     PC : thấy STATUS = 1 với POINT_INDEX mới → chụp 2 camera → lưu ảnh → bật M1005
     PLC: thấy M1005 → xoá M1005 → DONE + 1 → STATUS = 2 → đi điểm tiếp
4. PLC: về gốc → STATUS = 3
5. PC : kiểm đủ ảnh (n × 2) → tắt M1100
6. PLC: STATUS = 0 (sẵn sàng bo tiếp theo)

Huỷ    : PC tắt M1100 giữa chừng   → PLC dừng, về gốc, STATUS = 0
PC lỗi : PC bật M1006              → PLC dừng, về gốc, STATUS = 0 (hoặc 9)
PLC lỗi: STATUS = 9, ALARM_CODE    → PC đánh dấu bo ERROR, hiện mã lỗi trên giao diện
Timeout: PC chờ quá 15 s cho điểm đầu tiên, hoặc quá 30 s giữa hai điểm → PC báo lỗi
Mất kết nối: M1500 không được xoá trong 3 s → PLC báo lỗi kết nối (D1800 = 2)
```

### A4. Câu hỏi cho nhóm PLC

- [ ] **Q-PLC1.** Đồng ý chuyển kích thước bo và FOV sang vùng PC ghi (D4002–D4009) không? Hay muốn PC ghi thẳng vào
  D900 / D902 / D908 / D910 (khi đó phải bỏ quy tắc "dưới 1000 là PC chỉ đọc")?
- [ ] **Q-PLC2.** Tín hiệu "đã tới điểm, PC chụp đi" là D1000 = 1, M1000, hay cả hai? M1000 trong Excel nghĩa là gì?
- [ ] **Q-PLC3.** Thêm được STATUS = 3 (xong toàn bộ, đã về gốc) và STATUS = 9 (alarm) kèm D1001 mã lỗi không?
  Nếu được, xin danh sách mã lỗi.
- [ ] **Q-PLC4.** PLC gửi được POINT_INDEX / ROW / COL không? Nếu không, PLC đi theo thứ tự nào: từng hàng một chiều
  hay zig-zag, bắt đầu từ góc nào, hàng đi theo trục X hay Y? (Cần để đặt đúng tên file `r{hàng}c{cột}`.)
- [ ] **Q-PLC5.** Dùng bit START nào (đề xuất M1100)? PC tắt START giữa chừng thì PLC có dừng và về gốc không?
- [ ] **Q-PLC6.** Đơn vị có đúng 0,01 mm không? Số 32-bit có word thấp trước không?
- [ ] **Q-PLC7.** Có chồng lấn giữa hai ô chụp liền nhau không (PLC đi bước nhỏ hơn FOV)? Nếu có thì bao nhiêu?
  Cần để AI ghép ảnh cho đúng.
- [ ] **Q-PLC8.** PLC có nhận lệnh M1006 (PC báo lỗi) không, hay chỉ dựa vào việc PC tắt START?
- [ ] **Q-PLC9.** IP và cổng SLMP của PLC (config hiện ghi 192.168.125.55:5000)? Đã bật SLMP binary/TCP trong GX Works3 chưa?
- [ ] **Q-PLC10.** Camera được chụp theo lệnh của PC (cách hiện tại), hay PLC kích chụp trực tiếp bằng dây (hardware trigger)?

### A5. Checklist PLC

**Nhóm PLC / họp chung**

- [ ] **Chốt bảng thanh ghi cuối cùng** (A2), ghi lại vào `docs/PLC_Register_Map.xlsx`.
  *Ý nghĩa:* đây là "hợp đồng" duy nhất giữa PC và PLC. Lệch một địa chỉ là máy đứng hoặc chụp sai.
- [ ] **Chốt trình tự bắt tay** (A3), kể cả các trường hợp huỷ, lỗi, timeout.
  *Ý nghĩa:* hai bên viết code độc lập; trình tự rõ thì khi ghép lại mới chạy được ngay.
- [ ] **Nhóm PLC nạp chương trình và tự thử trước**, bằng cách tự bật/tắt bit giả làm PC trong GX Works3 (monitor).
  *Ý nghĩa:* tìm lỗi của PLC trước buổi ghép, buổi ghép chỉ còn lỗi giao tiếp.
- [ ] **Cấu hình mạng:** IP của PLC và của PC cùng dải mạng, không trùng nhau. Hiện IP PLC trong config đang trùng IP
  Ethernet của máy AOI cũ.
  *Ý nghĩa:* trùng IP thì không kết nối được.

**Phía PC (code trong repo, làm sau khi chốt)**

- [ ] **Cập nhật địa chỉ trong `config.yaml`** theo bản đã chốt.
  *Ý nghĩa:* app đọc địa chỉ từ config, phần lớn không phải sửa code.
- [ ] **Đưa các mã trạng thái (0/1/2/3/9) từ hằng số trong `plc.py` ra `config.yaml`.**
  *Ý nghĩa:* nhóm PLC đổi mã thì chỉ sửa config.
- [ ] **Hỗ trợ yêu cầu chụp dạng bit M** (nếu Q-PLC2 chọn M1000).
- [ ] **Tự tính hàng/cột từ thứ tự điểm** (nếu Q-PLC4 là PLC không gửi được hàng/cột).
- [ ] **Thêm M1006 (PC báo lỗi), STATUS = 9 và ALARM_CODE**, hiện mã lỗi trên giao diện.
  *Ý nghĩa:* hai bên biết bên kia gặp sự cố và cùng dừng an toàn.
- [ ] **Đọc D925 (tiến độ) và D1800 (trạng thái kết nối) để hiển thị.**
- [ ] **Sửa PLC giả lập (`sim/plc_sim.py`) theo đúng trình tự mới, thêm test.**
  *Ý nghĩa:* chạy thử toàn bộ trên máy văn phòng trước khi có PLC thật.
- [ ] **Thêm công cụ `plctest`:** đọc/ghi thử từng thanh ghi với PLC thật, không chạy cả quy trình.
  *Ý nghĩa:* buổi đầu nối PLC chỉ cần kiểm "ghi được, đọc được" trước.

---

## PHẦN B – Camera

### B1. Suy ra gì từ việc dùng IDS peak

- IDS peak là phần mềm của hãng **IDS Imaging Development Systems** (Đức), dùng cho camera công nghiệp
  **uEye** (dòng USB3 `U3-…` hoặc GigE `GV-…`).
- Thư viện Python chính thức: `ids_peak` (điều khiển camera), `ids_peak_ipl` (chuyển đổi ảnh, ví dụ Bayer → RGB),
  `ids_peak_afl` (tự động lấy nét/phơi sáng, tuỳ chọn).
- Ảnh PNG khoảng 20 MB khớp với cảm biến **khoảng 20 MP màu** (ví dụ 5472 × 3648). Đây chỉ là phỏng đoán.
- Cách xác nhận: mở **IDS peak Cockpit** → xem tên model và số serial của từng camera.
- Cấu hình chỉnh trên Cockpit (phơi sáng, gain, white balance, ROI) có thể **lưu ra file `.cset` hoặc vào UserSet
  trên camera**. Code Python nạp lại được, nên không phải chỉnh lại trong code.

### B2. Giải pháp tích hợp: adapter

```
Code camera của người làm camera   (file riêng; phía app không sửa file này)
        ▲  chỉ gọi vài hàm đã thống nhất (B3)
src/aoi/devices/ids_camera.py      (adapter, khoảng 50 dòng)
        ▲  đúng giao diện Camera có sẵn: open / close / ready / capture
core/workflow.py                   (không đổi)
```

Vì sao chọn cách này:
- **Người làm camera cập nhật code thì chỉ cần thay file của họ.** Họ có đổi tên hàm thì chỉ sửa adapter, quy trình
  chụp không bị ảnh hưởng.
- **Hai bên làm song song:** họ thử bằng Cockpit và script của họ, app thử bằng camera giả lập.
- **Code của họ không đụng tới PLC, giao diện hay DB.** Chỉ có `workflow.py` gọi camera, và gọi từ một luồng duy nhất.

### B3. "Hợp đồng" tối thiểu với người làm camera

Code camera chỉ cần cung cấp một class (tên gì cũng được) có các hàm sau:

```python
class MyCamera:
    def __init__(self, serial: str, settings_file: str | None = None): ...
    def open(self) -> None: ...          # mở camera theo serial, nạp cấu hình (.cset / UserSet)
    def is_ready(self) -> bool: ...      # camera đang mở và dùng được
    def grab(self, path: str) -> tuple[int, int]: ...  # chụp 1 ảnh, LƯU ĐÚNG path, trả (width, height)
    def close(self) -> None: ...
```

Quy tắc:
1. `grab()` **chạy đồng bộ**: chỉ trả về khi file đã ghi xong trên đĩa.
2. **Lưu đúng `path` app đưa vào.** Không tự đặt tên, không tự chọn thư mục (tên file đã thống nhất với nhóm AI).
3. **Lỗi thì raise exception** có nội dung rõ ràng, không `print` rồi bỏ qua.
4. Không mở cửa sổ giao diện, không tự tạo thread, không gọi PLC.
5. Có timeout khi chờ ảnh (ví dụ 5 s), quá thời gian thì raise exception.
6. Mở camera theo **số serial** để không nhầm camera F với camera B.

### B4. Câu hỏi cho người làm camera

- [ ] **Q-CAM1.** Model camera là gì? Số serial của 2 camera? Camera nào chụp mặt trước (F), camera nào mặt sau (B)?
- [ ] **Q-CAM2.** Code hiện tại đã có hàm chụp rồi lưu theo đường dẫn được truyền vào chưa? Theo được hợp đồng B3 không?
- [ ] **Q-CAM3.** Cấu hình chỉnh trên Cockpit đã lưu ra file `.cset` hoặc UserSet chưa? File ở đâu?
- [ ] **Q-CAM4.** Đang chụp theo lệnh từ phần mềm (software trigger) hay chụp liên tục? Có dùng dây kích từ PLC không?
- [ ] **Q-CAM5.** Mỗi lần chụp và lưu mất bao lâu? (Ảnh hưởng trực tiếp tới thời gian kiểm một bo.)
- [ ] **Q-CAM6.** Ảnh màu hay xám? Định dạng pixel trên camera là gì (Mono8 / BayerRG8 / RGB8)?
- [ ] **Q-CAM7.** Code viết bằng Python phiên bản nào? Dùng thư viện gì (`ids_peak`, `opencv`, …)?
  App đang chạy Python 3.11.

### B5. Checklist camera

**Người làm camera**

- [ ] **Chỉnh nét, phơi sáng, ánh sáng trên Cockpit, lưu cấu hình ra file hoặc UserSet.**
  *Ý nghĩa:* code chỉ việc nạp lại, ảnh luôn giống lúc chỉnh.
- [ ] **Viết class theo hợp đồng B3, kèm một script thử chụp 1 ảnh mỗi camera.**
  *Ý nghĩa:* phần đó chạy độc lập được thì ghép vào app gần như chắc chắn chạy.
- [ ] **Đo thời gian chụp và lưu mỗi ảnh** (Q-CAM5).
- [ ] **Trả lời các câu hỏi nén ảnh ở PHẦN C.**

**Phía app (code trong repo)**

- [ ] **Viết `devices/ids_camera.py`** (adapter), đăng ký `type: ids` trong `make_camera()`.
  *Ý nghĩa:* nối code camera vào quy trình chụp mà không sửa `workflow.py`.
- [ ] **Thêm vào `config.yaml` cho mỗi camera:** `serial`, `settings_file`, `timeout_sec`.
  *Ý nghĩa:* đổi camera hoặc đổi cấu hình không phải sửa code.
- [ ] **Tách cờ giả lập:** hiện `--sim` ép cả camera về giả lập (`config.py` dòng 151–154). Cần cho phép
  **PLC giả lập + camera thật** (ví dụ `--sim-plc`).
  *Ý nghĩa:* chạy cả quy trình với camera thật trước khi có PLC.
- [ ] **Thêm công cụ `python -m aoi.camtest`:** chụp 1 ảnh mỗi camera qua chính adapter, lưu vào thư mục tạm, in thời gian.
  *Ý nghĩa:* người làm camera tự kiểm phần tích hợp, không cần biết cả app.
- [ ] **Ghi vào README:** phải **đóng IDS peak Cockpit** trước khi mở app (mỗi camera chỉ cho một chương trình dùng).
- [ ] **Dự phòng:** nếu người làm camera không kịp, phía app tự viết driver bằng `ids_peak` (khoảng 120–150 dòng):
  mở theo serial → nạp UserSet → software trigger → bắt đầu thu ảnh → kích chụp → chờ ảnh → chuyển RGB → lưu file.

---

## PHẦN C – Nén ảnh

### C1. Bối cảnh

- Ảnh PNG hiện **khoảng 20 MB/ảnh**. PNG nén không mất dữ liệu, nhưng ảnh PCB nhiều chi tiết nên gần như không nhỏ đi.
- Ví dụ bo 160 × 120 mm, FOV 40 mm: 12 điểm × 2 camera = 24 ảnh ≈ **480 MB/bo**. 500 bo/ngày ≈ **240 GB/ngày**.
- Ảnh lớn còn làm **chậm dây chuyền**: ghi PNG 20 MP và tạo thumbnail mất khoảng 1–2 s/ảnh, PLC phải đứng chờ.
- Nhóm AI cho biết không cần ảnh lớn như vậy.

### C2. Căn cứ để chọn mức nén

1. **Căn cứ vật lý: lỗi nhỏ nhất phải còn đủ số pixel.**
   - Độ phân giải hiện tại = FOV / số pixel. Ví dụ 40 mm / 5472 px ≈ **7,3 µm/px**.
   - Độ phân giải cần = kích thước lỗi nhỏ nhất / số pixel tối thiểu model cần.
     Ví dụ lỗi 0,1 mm, cần khoảng 10 px → **10 µm/px** → giảm cạnh ảnh khoảng 1,4 lần là được.
2. **Căn cứ từ model:** model nhận ảnh đầu vào kích thước bao nhiêu (640 / 1024 / 1280 px…)? Nó thu nhỏ cả ảnh
   hay cắt thành từng ô? Nếu thu nhỏ cả ảnh thì mọi pixel vượt quá kích thước đầu vào đều thừa.
3. **Căn cứ thực nghiệm (quyết định cuối cùng):** thử các mức nén trên tập ảnh đã gán nhãn của nhóm AI.
   Chọn mức nhỏ nhất mà model **không bỏ sót thêm lỗi nào** (recall không giảm).

### C3. Câu hỏi về nén ảnh

- [ ] **Q-NEN1 (người làm camera).** Có thể cắt vùng ảnh (ROI) đúng bằng FOV ngay trên camera không?
- [ ] **Q-NEN2 (người làm camera).** Có thể gộp 2×2 pixel (binning) trên camera không? Bật thì ảnh có nhiễu hay mờ hơn không?
- [ ] **Q-NEN3 (người làm camera).** Lưu JPEG chất lượng 95 / 90 (hoặc WebP) thay cho PNG thì mỗi ảnh mất bao lâu, được bao nhiêu MB?
- [ ] **Q-NEN4 (nhóm AI).** Lỗi nhỏ nhất cần phát hiện là gì, kích thước bao nhiêu mm?
- [ ] **Q-NEN5 (nhóm AI).** Model nhận ảnh đầu vào kích thước bao nhiêu? Thu nhỏ cả ảnh hay cắt thành ô?
- [ ] **Q-NEN6 (nhóm AI).** Có cần ảnh màu không, hay ảnh xám là đủ?
- [ ] **Q-NEN7 (nhóm AI).** Chấp nhận nén có mất dữ liệu (JPEG/WebP) không, hay bắt buộc không mất dữ liệu (PNG / WebP lossless)?

### C4. Checklist nén ảnh

- [ ] **Nhóm AI trả lời Q-NEN4…7.**
  *Ý nghĩa:* biết giới hạn dưới của độ phân giải và định dạng được phép dùng.
- [ ] **Người làm camera tạo vài bộ ảnh mẫu từ cùng một bo** (gốc, thu nhỏ 1,5×, thu nhỏ 2×, JPEG 95 / 90, binning 2×2),
  ghi lại MB/ảnh và thời gian lưu.
  *Ý nghĩa:* có số liệu thật để so sánh.
- [ ] **Nhóm AI chạy model trên các bộ đó**, so tỷ lệ bắt lỗi (recall) và tỷ lệ báo nhầm với ảnh gốc.
  *Ý nghĩa:* đây là bước quyết định mức nén, không chọn theo cảm tính.
- [ ] **Chốt cấu hình:** ROI / binning / độ phân giải / định dạng / chất lượng. Ghi vào tài liệu.
- [ ] **Nếu đổi đuôi file (.png → .jpg/.webp): báo nhóm AI**, sửa `IMAGE_EXT` trong `storage.py`
  (worker mẫu đã đọc được `.jpg`).
  *Ý nghĩa:* tên file nằm trong quy ước với nhóm AI.
- [ ] **Ưu tiên nén trên camera (ROI, binning), sau đó mới nén bằng phần mềm** trong `grab()`.
  *Ý nghĩa:* nén từ gốc thì nhẹ cho cả camera, đường truyền, ổ cứng và CPU.
