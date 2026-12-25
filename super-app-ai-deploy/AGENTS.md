# Super App AI — ICM Architect Root Map

> Tài liệu chỉ đường cho AI (Antigravity — Cách 3, hoặc AI Engine — Cách 1) khi tạo mới hoặc chỉnh sửa các App con bên trong **Super App AI**.

## Kiến trúc 2 tầng bắt buộc
1. **Tầng Super App (`app/`, `static/`, `data/superapp.db`):**
   - Quản lý màn hình chính (Home Launcher), danh sách app con, lịch sử chạy ICM, định tuyến `/apps/{slug}/*`, build Android `.apk`, và đồng bộ Cloudflare Tunnel / Worker KV.
   - **KHÔNG** lưu dữ liệu nghiệp vụ của các app con vào `data/superapp.db`.
2. **Tầng App con (`apps/<slug>/`):**
   - Mỗi thư mục trong `apps/` là **1 ứng dụng hoàn toàn độc lập**, có:
     - Backend API riêng (`02_backend/router.py`)
     - CSDL SQLite riêng (`03_database/app.db`) dùng chung cho cả **Web App** và **Mobile APK**
     - Giao diện Web riêng (`04_web/index.html`)
     - Cấu hình & file `.apk` riêng (`05_mobile/output/<slug>.apk`)
     - Bộ đóng gói Cloud tùy chọn (`Dockerfile`, `render.yaml`, `standalone.py`)

## Quy tắc ICM Architect bắt buộc khi tạo/sửa App con (`apps/<slug>/`)
Mỗi App con phải tuân thủ đúng 6 bước tuần tự:

1. `01_spec/spec.md` + `manifest.json` + `AGENTS.md`:
   - Chốt yêu cầu, danh sách bảng CSDL, danh sách API endpoints.
   - **Cửa kiểm tra 01:** `manifest.json` có đủ `slug`, `name`, `description`, `icon`, `color`, `version`, `has_mobile`.
2. `03_database/schema.sql` → khởi tạo `03_database/app.db`:
   - Chỉ viết câu lệnh SQLite hợp lệ (`CREATE TABLE IF NOT EXISTS ...`).
   - **Cửa kiểm tra 02:** Chạy `schema.sql` vào SQLite không báo lỗi.
3. `02_backend/router.py`:
   - Bắt buộc định nghĩa hàm `create_router(db_path: Path) -> APIRouter`.
   - Mọi thao tác đọc/ghi dữ liệu chỉ dùng `sqlite3.connect(db_path)` (CSDL riêng của app đó).
   - Bắt buộc có endpoint `GET /health` trả về `{"status": "ok", "slug": "<slug>"}`.
   - Toàn bộ route sẽ tự động được gắn dưới prefix `/apps/<slug>/api`.
   - **Cửa kiểm tra 03:** Kiểm tra cú pháp Python, import sạch, gọi `GET /health` trả về HTTP 200.
4. `04_web/index.html`:
   - Giao diện Web App responsive (đẹp cả trên desktop lẫn trong Android APK WebView).
   - **QUAN TRỌNG:** Mọi lời gọi API phải dùng đường dẫn tương đối `./api/...` (ví dụ `fetch('./api/items')`) để tự chạy đúng trên cả `localhost`, Cloudflare Worker, Render và trong Mobile APK!
   - **Cửa kiểm tra 04:** File HTML hợp lệ, không dùng cứng `http://127.0.0.1` trong code gọi API.
5. `05_mobile/mobile_config.json` + Build `.apk` (nếu `has_mobile: true`):
   - `package_id` dạng `com.superapp.<slug_underscore>`.
   - Super App dùng `app/apk_builder.py` để biên dịch thẳng `05_mobile/output/<slug>.apk` từ Android SDK trên máy.
6. `06_verify/verify_report.json`:
   - Ghi nhận kết quả kiểm tra các bước 01–05.

## Quy trình phối hợp Cách 3 (Antigravity)
Khi người dùng yêu cầu tạo/sửa một app con trong cuộc hội thoại Antigravity:
1. Tạo/chỉnh sửa đúng cấu trúc trong `apps/<slug>/` theo 6 bước trên.
2. Kiểm tra `schema.sql`, `router.py` và `index.html` trước khi báo xong.
3. Người dùng bấm **Quét lại App** trên màn hình chính Super App (hoặc gọi `POST /api/system/rescan`) để app tự hiện lên và dùng ngay!
