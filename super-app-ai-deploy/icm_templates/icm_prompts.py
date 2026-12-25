"""ICM Architect structured prompts & standalone deployment templates for sub-apps."""

SUBAPP_AGENTS_TEMPLATE = """# {name} (`{slug}`) — ICM Architect Map

> App con độc lập nằm trong Super App AI. Cả Web App (`04_web/`) và Mobile APK (`05_mobile/`) dùng chung CSDL riêng tại `03_database/app.db` thông qua `02_backend/router.py`.

## Cấu trúc thư mục ICM (tuân thủ nghiêm ngặt thứ tự)
1. `01_spec/spec.md` — Đặc tả chức năng, bảng CSDL, danh sách API endpoints.
2. `03_database/schema.sql` & `03_database/app.db` — CSDL SQLite độc lập của riêng `{slug}`.
3. `02_backend/router.py` — FastAPI `create_router(db_path: Path) -> APIRouter`, mounted tại `/apps/{slug}/api`.
4. `04_web/index.html` — Giao diện Web & Mobile WebView (gọi API bằng đường dẫn tương đối `./api/...`).
5. `05_mobile/mobile_config.json` & `05_mobile/output/{slug}.apk` — Cấu hình & file cài đặt Android APK.
6. `06_verify/verify_report.json` — Báo cáo cửa kiểm tra (checkpoint).
"""

STANDALONE_PY_TEMPLATE = """\"\"\"Standalone launcher so this sub-app can be deployed independently on Render / Hugging Face Spaces.\"\"\"
import os
import sqlite3
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from importlib.util import module_from_spec, spec_from_file_location

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "03_database" / "app.db"
SCHEMA_PATH = BASE_DIR / "03_database" / "schema.sql"
WEB_DIR = BASE_DIR / "04_web"
ROUTER_PATH = BASE_DIR / "02_backend" / "router.py"

DB_PATH.parent.mkdir(parents=True, exist_ok=True)
if SCHEMA_PATH.is_file():
    with sqlite3.connect(str(DB_PATH)) as conn:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        conn.commit()

spec = spec_from_file_location("subapp_router", str(ROUTER_PATH))
mod = module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(mod)

app = FastAPI(title="{name}")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(mod.create_router(DB_PATH), prefix="/api")


@app.get("/")
def serve_index():
    return FileResponse(str(WEB_DIR / "index.html"))


if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
"""

SUBAPP_DOCKERFILE_TEMPLATE = """FROM python:3.11-slim

WORKDIR /app
RUN pip install --no-cache-dir fastapi uvicorn[standard]

COPY . /app
ENV PORT=10000
EXPOSE 10000

CMD ["sh", "-c", "uvicorn standalone:app --host 0.0.0.0 --port ${{PORT:-10000}}"]
"""

SUBAPP_RENDER_YAML_TEMPLATE = """services:
  - type: web
    name: {slug}-app
    runtime: docker
    plan: free
    healthCheckPath: /api/health
"""


def prompt_step_01_spec(slug: str, app_name: str, user_prompt: str) -> str:
    return f"""Bạn là kiến trúc sư phần mềm theo quy trình ICM Architect — BƯỚC 01 (SPECIFICATION).
Nhiệm vụ DUY NHẤT ở bước này: thiết kế đặc tả gọn gàng, thực tế cho ứng dụng con `{app_name}` (slug: `{slug}`).

Yêu cầu người dùng:
\"\"\"{user_prompt}\"\"\"

Hãy trả về ĐÚNG 1 khối JSON hợp lệ (không thêm giải thích ngoài JSON) với cấu trúc:
{{
  "name": "Tên hiển thị ngắn gọn tiếng Việt",
  "description": "Mô tả 1 câu súc tích",
  "icon": "1 emoji phù hợp",
  "color": "Mã màu hex nổi bật, ví dụ #6366f1 hoặc #10b981",
  "spec_markdown": "Nội dung đầy đủ cho file 01_spec/spec.md gồm: Mục tiêu, Các bảng SQLite (tên bảng, cột, kiểu), Danh sách API endpoints (bắt buộc có GET /health và đầy đủ CRUD), và các màn hình/tính năng chính của Web + Mobile."
}}
"""


def prompt_step_02_schema(slug: str, spec_md: str) -> str:
    return f"""Bạn là kỹ sư CSDL theo quy trình ICM Architect — BƯỚC 02 (DATABASE SCHEMA).
Chỉ đọc bản đặc tả sau và viết file `03_database/schema.sql` cho SQLite.

=== 01_spec/spec.md ===
{spec_md}

Yêu cầu nghiêm ngặt:
- CHỈ trả về câu lệnh SQL thuần cho SQLite (không giải thích dài dòng, có thể đặt trong ```sql ... ```).
- Mọi bảng dùng `CREATE TABLE IF NOT EXISTS ...`.
- Dùng kiểu chuẩn SQLite (`INTEGER PRIMARY KEY AUTOINCREMENT`, `TEXT`, `REAL`, `INTEGER`, `DEFAULT CURRENT_TIMESTAMP`).
- Không dùng cú pháp MySQL/PostgreSQL không hỗ trợ bởi SQLite.
"""


def prompt_step_03_backend(slug: str, spec_md: str, schema_sql: str) -> str:
    return f"""Bạn là kỹ sư Backend FastAPI theo quy trình ICM Architect — BƯỚC 03 (BACKEND ROUTER).
Chỉ dựa vào `01_spec/spec.md` và `03_database/schema.sql` để viết toàn bộ file `02_backend/router.py`.

=== 01_spec/spec.md ===
{spec_md}

=== 03_database/schema.sql ===
{schema_sql}

Yêu cầu KỸ THUẬT BẮT BUỘC:
1. Chỉ dùng thư viện chuẩn Python (`sqlite3`, `pathlib`, `typing`, `datetime`, `json`) + `fastapi` (`APIRouter`, `HTTPException`, `Query`) + `pydantic` (`BaseModel`, `Field`). Không import thư viện ngoài lạ.
2. BẮT BUỘC định nghĩa hàm: `def create_router(db_path: Path) -> APIRouter:`
3. Bên trong `create_router`, mọi thao tác CSDL chỉ kết nối tới `sqlite3.connect(str(db_path))` với `conn.row_factory = sqlite3.Row` và nhớ đóng kết nối (`with sqlite3.connect(...) as conn:`).
4. BẮT BUỘC có endpoint:
   `@router.get("/health")` trả về `{{"status": "ok", "slug": "{slug}"}}`.
5. KHÔNG thêm prefix `/apps/{slug}/api` vào các route (Super App tự gắn prefix `/apps/{slug}/api`). Ví dụ viết `@router.get("/items")`, `@router.post("/items")`, `@router.delete("/items/{{item_id}}")`.
6. Trả về mã nguồn Python hoàn chỉnh trong 1 khối ```python ... ``` (không cắt bớt, không để placeholder `# TODO`).
"""


def prompt_step_04_web(slug: str, app_name: str, color: str, spec_md: str, backend_code: str) -> str:
    return f"""Bạn là kỹ sư Frontend Web & Mobile WebView theo quy trình ICM Architect — BƯỚC 04 (WEB + MOBILE UI).
Dựa vào `01_spec/spec.md` và các API thực tế trong `02_backend/router.py`, hãy viết 1 file `04_web/index.html` hoàn chỉnh (HTML + CSS + JS thuần trong 1 file duy nhất, không cần build npm/React).

Tên app: {app_name} (slug: {slug}, màu chủ đạo: {color})

=== 01_spec/spec.md ===
{spec_md}

=== 02_backend/router.py ===
{backend_code}

Yêu cầu KỸ THUẬT BẮT BUỘC:
1. Giao diện tiếng Việt hiện đại, sạch đẹp, ưu tiên Mobile-First (chạy mượt cả trên điện thoại Android APK WebView lẫn màn hình Desktop).
2. MỌI lời gọi API PHẢI dùng đường dẫn tương đối bắt đầu bằng `./api/` (ví dụ `fetch('./api/items')`, `fetch('./api/items', {{method:'POST', ...}})`). TUYỆT ĐỐI KHÔNG hardcode `http://localhost` hay `/apps/...`.
3. Khớp chính xác 100% tên endpoint, method và tên trường JSON từ `02_backend/router.py`.
4. Có trạng thái loading, thông báo lỗi rõ ràng, xử lý danh sách trống thân thiện, nút tải lại dữ liệu, và không phụ thuộc CDN bắt buộc (font hệ thống `system-ui`).
5. Trả về toàn bộ nội dung file HTML trong 1 khối ```html ... ``` hoàn chỉnh.
"""
