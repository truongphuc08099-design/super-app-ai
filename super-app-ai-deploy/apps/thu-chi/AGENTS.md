# Quản lý Thu Chi (`thu-chi`) — ICM Architect Map

> Ứng dụng mẫu xây theo **Cách 3 (Antigravity + ICM Architect)**.
> Cả Web App (`04_web/index.html`) và Mobile Android APK (`05_mobile/output/thu-chi.apk`) dùng chung CSDL SQLite độc lập tại `03_database/app.db`.

## 6 bước ICM
1. `01_spec/spec.md` — Đặc tả nghiệp vụ, bảng `transactions`, danh sách API.
2. `03_database/schema.sql` + `03_database/app.db` — CSDL SQLite riêng của `thu-chi`.
3. `02_backend/router.py` — API `/health`, `/summary`, `/transactions` (GET/POST/DELETE).
4. `04_web/index.html` — Giao diện mobile-first gọi `./api/...`.
5. `05_mobile/output/thu-chi.apk` — File cài đặt Android APK.
6. `06_verify/verify_report.json` — Kết quả nghiệm thu tự động.
