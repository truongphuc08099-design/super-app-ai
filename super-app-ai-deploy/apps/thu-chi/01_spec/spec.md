# 01 — Đặc tả Quản lý Thu Chi (`thu-chi`)

## Mục tiêu
Giúp người dùng ghi chép nhanh các khoản **Thu** (`income`) và **Chi** (`expense`), xem tổng thu, tổng chi và số dư hiện tại đồng bộ tức thì giữa Web và ứng dụng Android `.apk`.

## Bảng CSDL SQLite (`03_database/app.db`)
- `transactions`:
  - `id INTEGER PRIMARY KEY AUTOINCREMENT`
  - `tx_type TEXT NOT NULL CHECK(tx_type IN ('income', 'expense'))`
  - `amount REAL NOT NULL`
  - `category TEXT NOT NULL`
  - `note TEXT DEFAULT ''`
  - `tx_date TEXT NOT NULL`
  - `created_at TEXT DEFAULT CURRENT_TIMESTAMP`

## API Endpoints (`/apps/thu-chi/api/...`)
- `GET /health` — Kiểm tra tình trạng backend + DB.
- `GET /summary` — Tổng thu, tổng chi, số dư, số giao dịch.
- `GET /transactions?tx_type=...` — Danh sách giao dịch mới nhất.
- `POST /transactions` — Thêm giao dịch mới.
- `DELETE /transactions/{tx_id}` — Xóa giao dịch.
