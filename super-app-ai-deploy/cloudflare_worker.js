// Cloudflare Worker — Cổng vào cố định MIỄN PHÍ 24/7 cho Super App AI & toàn bộ App con + Mobile APK
// Mọi đường dẫn:
//   - /                       -> Màn hình chính Super App AI
//   - /apps/<slug>/           -> Web App riêng của App con
//   - /apps/<slug>/api/...    -> Backend + CSDL riêng (dùng chung cho Web và Mobile APK)
//   - /apps/<slug>/app.apk    -> Tải file cài đặt Android APK của App con
//
// Cron Trigger gợi ý (Settings -> Trigger Events -> Cron Triggers): */10 * * * *

const KV_KEY = "superapp_url";
const UPDATE_SECRET = "superapp2026";

export default {
  async fetch(request, env) {
    const kv = env.SUPERAPP_KV || env.superapp || env.REDIRECT_KV || env.gifchat;
    if (!kv) {
      return new Response(
        "Chưa gắn KV Binding (tên biến gợi ý: SUPERAPP_KV) trong Settings -> Bindings!",
        {
          status: 500,
          headers: { "content-type": "text/plain; charset=utf-8" },
        }
      );
    }

    const incomingUrl = new URL(request.url);

    // Endpoint nội bộ cập nhật URL tunnel / Render / HF Spaces qua KV Binding (không cần API Token)
    if (incomingUrl.pathname === "/__update_tunnel" && request.method === "POST") {
      const secret = request.headers.get("x-update-secret") || "";
      if (secret !== UPDATE_SECRET) {
        return new Response(JSON.stringify({ detail: "Sai mật khẩu cập nhật." }), {
          status: 403,
          headers: { "content-type": "application/json; charset=utf-8" },
        });
      }
      const newUrl = (await request.text()).trim().replace(/\/+$/, "");
      if (!newUrl.startsWith("https://")) {
        return new Response(JSON.stringify({ detail: "URL backend không hợp lệ." }), {
          status: 400,
          headers: { "content-type": "application/json; charset=utf-8" },
        });
      }
      await kv.put(KV_KEY, newUrl);
      return new Response(JSON.stringify({ ok: true, saved: newUrl }), {
        status: 200,
        headers: { "content-type": "application/json; charset=utf-8" },
      });
    }

    const targetBase = await kv.get(KV_KEY);
    if (!targetBase) {
      return new Response(
        `<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Super App AI Offline</title></head>
        <body style="font-family:system-ui;background:#0b1020;color:#f1f5f9;display:grid;place-items:center;min-height:100vh;margin:0;text-align:center;padding:24px">
          <div style="max-width:480px">
            <h2>Super App AI chưa kết nối backend</h2>
            <p style="color:#94a3b8;line-height:1.6">Hãy mở <code>start_public.bat</code> trên máy Windows (để tự đẩy tunnel lên KV) hoặc dán URL Render/Hugging Face vào KV key <code>${KV_KEY}</code>.</p>
          </div>
        </body></html>`,
        { status: 503, headers: { "content-type": "text/html; charset=utf-8" } }
      );
    }

    const cleanBase = targetBase.trim().replace(/\/+$/, "");
    const targetUrl = new URL(incomingUrl.pathname + incomingUrl.search, cleanBase);

    const headers = new Headers(request.headers);
    headers.delete("host");
    headers.set("x-forwarded-host", incomingUrl.host);
    headers.set("x-forwarded-proto", "https");

    const init = {
      method: request.method,
      headers,
      redirect: "manual",
    };

    if (!["GET", "HEAD"].includes(request.method.toUpperCase())) {
      init.body = request.body;
    }

    try {
      const upstream = await fetch(targetUrl.toString(), init);
      const respHeaders = new Headers(upstream.headers);
      respHeaders.set("x-superapp-proxy", "cloudflare-worker-kv");

      return new Response(upstream.body, {
        status: upstream.status,
        statusText: upstream.statusText,
        headers: respHeaders,
      });
    } catch (err) {
      return new Response(
        JSON.stringify({
          detail:
            "Không kết nối được tới máy chủ Super App AI (máy tính đang tắt hoặc Render/Space đang khởi động lại).",
          error: String(err),
        }),
        { status: 502, headers: { "content-type": "application/json; charset=utf-8" } }
      );
    }
  },

  // Cron Trigger giữ Render / Hugging Face Space luôn thức 24/7
  async scheduled(event, env, ctx) {
    const kv = env.SUPERAPP_KV || env.superapp || env.REDIRECT_KV || env.gifchat;
    if (!kv) return;
    const targetBase = await kv.get(KV_KEY);
    if (!targetBase) return;
    const healthUrl = `${targetBase.trim().replace(/\/+$/, "")}/api/health`;
    ctx.waitUntil(
      fetch(healthUrl, {
        method: "GET",
        headers: { "User-Agent": "SuperAppAI-KeepAlive/1.0" },
      }).catch(() => {})
    );
  },
};
