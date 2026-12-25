# Super App AI — ICM Architect Hub (Web + Mobile APK + CSDL riêng)

Super App AI áp dụng cấu trúc thư mục tuần tự của **ICM Architect**, hỗ trợ đồng thời:
- **Cách 1 (AI API tự xây 6 bước ICM):** Dán Gemini API Key (hoặc OpenAI/OpenRouter/Ollama) → gõ prompt ngay trong giao diện → tự sinh Đặc tả → CSDL SQLite riêng → Backend FastAPI → Web App → Mobile Android `.apk` → kiểm tra từng cửa rồi ghim lên Màn hình chính.
- **Cách 3 (Phối hợp Antigravity):** Antigravity trực tiếp xây/sửa app vào thư mục `apps/<slug>/` → bấm **Quét lại App** là tự hiện lên Màn hình chính, có nút **Mở Web**, **Build `.apk`** và **QR tải về điện thoại**.

---

## Kiến trúc 2 tầng tách bạch
1. **Super App (`data/superapp.db`):** Chỉ lưu danh bạ app con, trạng thái các bước ICM và cài đặt AI/Cloudflare.
2. **Từng App con (`apps/<slug>/`):** Độc lập 100%, gồm `01_spec/`, `02_backend/`, `03_database/app.db` (CSDL riêng dùng chung Web + Mobile), `04_web/`, `05_mobile/output/<slug>.apk`, `06_verify/`, cộng thêm `Dockerfile` + `render.yaml` riêng.

---

## Chạy nhanh trên máy Windows
1. Nháy đúp `start_public.bat` (hoặc chạy `.\start_public.ps1` trong PowerShell).
2. Mở trình duyệt vào `http://127.0.0.1:8080`.
3. `cloudflared.exe` tự bật tunnel công khai và tự đồng bộ vào **Cloudflare Worker cố định** (nếu đã cấu hình).

---

## Những việc BẠN cần thao tác để triển khai hoàn chỉnh

### Việc 1: Tạo link cố định miễn phí trên Cloudflare (chỉ làm 1 lần ~3 phút)
1. Vào **Cloudflare Dashboard → Storage & databases → Workers KV** → tạo 1 Namespace mới tên **`SUPERAPP_KV`** *(hoặc dùng lại KV namespace cũ nếu muốn, key mặc định là `superapp_url`)*.
2. Vào **Workers & Pages → Create → Create Worker**, đặt tên ví dụ **`superapp`** → bấm **Deploy**.
3. Mở Worker `superapp` → **Edit code** → dán toàn bộ nội dung file `cloudflare_worker.js` → bấm **Deploy**.
4. Trong Worker `superapp` → **Settings → Bindings → Add → KV namespace**:
   - **Variable name:** `SUPERAPP_KV`
   - **KV namespace:** chọn `SUPERAPP_KV` vừa tạo → **Save**.
5. *(Tùy chọn giữ thức nếu chạy Render/HF Spaces)* Trong **Settings → Trigger Events → Cron Triggers** → thêm `*/10 * * * *`.
6. Mở Super App → **⚙️ Cài đặt & Cloudflare** → dán URL Worker (VD `https://superapp.<subdomain>.workers.dev`) vào ô **CF_WORKER_URL** → bấm **Lưu & Đồng bộ Cloudflare**.

### Việc 2: Lấy Gemini API Key miễn phí cho Cách 1 (nếu muốn bấm tạo app trực tiếp trên giao diện)
1. Vào https://aistudio.google.com/apikey → bấm **Create API key**.
2. Mở Super App → **⚙️ Cài đặt & Cloudflare** → dán Key vào mục **AI Engine (Cách 1)** → bấm **Lưu cấu hình AI**.

### Việc 3: (Tùy chọn) Đẩy lên Render / Hugging Face Spaces để chạy 24/7 khi tắt máy
- **Đẩy toàn bộ Super App lên Render:**
  1. Push thư mục `super-app-ai` lên 1 repo GitHub.
  2. Vào https://dashboard.render.com → **New + → Blueprint** (hoặc **Web Service → Docker**) → chọn repo đó (`render.yaml` và `Dockerfile` đã cấu hình sẵn).
  3. Lấy URL Render (`https://super-app-ai.onrender.com`) → vào Cloudflare KV `SUPERAPP_KV` đặt key `superapp_url` = URL Render đó.
  - **Lưu ý quan trọng khi chạy Render Free:** Ổ đĩa của Render Free sẽ reset khi redeploy/ngủ và RAM 512MB không build được `.apk`. Do đó cách ngon nhất là **tạo app + build `.apk` ở máy Windows**, rồi nếu muốn 1 app nào chạy 24/7 trên Cloud thì commit thư mục `apps/<slug>/` lên Git (hoặc nối CSDL cloud như Turso/Cloudflare D1).
