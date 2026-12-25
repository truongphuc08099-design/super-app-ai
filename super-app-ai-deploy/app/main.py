import io
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import qrcode
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.apk_builder import AndroidApkBuilder
from app.icm_engine import ICMAppBuilderEngine
from app.registry_db import RegistryDB
from app.subapp_runtime import SubAppRuntimeManager
from app.tunnel import CloudflareTunnelManager

PROJECT_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_DIR / "static"
APPS_DIR = PROJECT_DIR / "apps"
REGISTRY_DB_PATH = PROJECT_DIR / "data" / "superapp.db"
PORT = int(os.environ.get("PORT", "8080"))

registry_db = RegistryDB(REGISTRY_DB_PATH)
runtime_mgr = SubAppRuntimeManager(APPS_DIR, registry_db)
tunnel_mgr = CloudflareTunnelManager(PROJECT_DIR, port=PORT)
apk_builder = AndroidApkBuilder(PROJECT_DIR)
icm_engine = ICMAppBuilderEngine(PROJECT_DIR, registry_db, runtime_mgr, apk_builder, tunnel_mgr)


@asynccontextmanager
async def lifespan(app: FastAPI):
    runtime_mgr.scan_all()
    auto_tunnel = os.environ.get("AUTO_START_TUNNEL", "off").strip().lower()
    if os.environ.get("CLOUD_MODE") != "1" and auto_tunnel != "off":
        if auto_tunnel == "named" or (auto_tunnel == "auto" and tunnel_mgr.tunnel_token):
            tunnel_mgr.start(mode="named")
        elif auto_tunnel in ("auto", "quick"):
            tunnel_mgr.start(mode="quick")
    yield
    tunnel_mgr.stop()


app = FastAPI(title="Super App AI — ICM Architect Hub", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---- Pydantic Schemas ----
class CreateAppApiRequest(BaseModel):
    name: str
    prompt: str
    slug: Optional[str] = None
    build_mobile_apk: bool = True


class ScaffoldAntigravityRequest(BaseModel):
    name: str
    prompt: str
    slug: Optional[str] = None
    icon: str = "✨"
    color: str = "#6366f1"
    has_mobile: bool = True


class BuildApkRequest(BaseModel):
    target_url: Optional[str] = None


class AiSettingsRequest(BaseModel):
    provider: str = "gemini"
    api_key: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None


class CloudflareSettingsRequest(BaseModel):
    account_id: Optional[str] = None
    worker_public_url: Optional[str] = None
    worker_secret: Optional[str] = None
    kv_key: Optional[str] = None
    kv_api_token: Optional[str] = None
    kv_namespace_id: Optional[str] = None
    tunnel_token: Optional[str] = None
    custom_public_url: Optional[str] = None


class TunnelStartRequest(BaseModel):
    mode: str = "quick"


# ---- Super App Core System APIs ----
@app.get("/api/health")
def api_health():
    return {
        "status": "ok",
        "service": "super-app-ai",
        "apps_count": len(registry_db.list_apps()),
        "cloud_mode": os.environ.get("CLOUD_MODE") == "1",
    }


@app.get("/api/system/status")
def api_system_status():
    ai_cfg = icm_engine.get_ai_config()
    return {
        "project_dir": str(PROJECT_DIR),
        "apps_dir": str(APPS_DIR),
        "registry_db": str(REGISTRY_DB_PATH),
        "cloud_mode": os.environ.get("CLOUD_MODE") == "1",
        "ai": {
            "provider": ai_cfg["provider"],
            "model": ai_cfg["model"],
            "base_url": ai_cfg["base_url"],
            "has_api_key": bool(ai_cfg["api_key"]),
            "configured": ai_cfg["configured"],
        },
        "tunnel": tunnel_mgr.get_status(),
        "android_toolchain": apk_builder.detect_toolchain(),
    }


@app.post("/api/system/rescan")
def api_rescan_apps():
    apps = runtime_mgr.scan_all()
    return {"ok": True, "apps": apps}


# ---- Sub-Apps Management APIs ----
@app.get("/api/apps")
def api_list_apps():
    return {"apps": registry_db.list_apps()}


@app.get("/api/apps/{slug}")
def api_get_app(slug: str):
    try:
        details = runtime_mgr.get_app_details(slug)
        base_url = tunnel_mgr.get_preferred_base_url().rstrip("/")
        details["web_path"] = f"/apps/{slug}/"
        details["web_public_url"] = f"{base_url}/apps/{slug}/"
        details["apk_download_path"] = f"/apps/{slug}/app.apk"
        details["apk_public_url"] = f"{base_url}/apps/{slug}/app.apk"
        return details
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/apps/create-via-api")
def api_create_via_api(body: CreateAppApiRequest):
    if not body.name.strip() or not body.prompt.strip():
        raise HTTPException(status_code=400, detail="Vui lòng nhập tên app và mô tả yêu cầu.")
    try:
        run = icm_engine.start_build(
            app_name=body.name,
            prompt=body.prompt,
            slug=body.slug,
            build_mobile_apk=body.build_mobile_apk,
        )
        return {"ok": True, "run": run}
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/apps/scaffold-antigravity")
def api_scaffold_antigravity(body: ScaffoldAntigravityRequest):
    if not body.name.strip() or not body.prompt.strip():
        raise HTTPException(status_code=400, detail="Vui lòng nhập tên app và mô tả yêu cầu.")
    res = runtime_mgr.scaffold_icm_skeleton(
        name=body.name,
        prompt=body.prompt,
        slug=body.slug,
        icon=body.icon,
        color=body.color,
        has_mobile=body.has_mobile,
        source_mode="antigravity",
    )
    return {"ok": True, **res}


@app.post("/api/apps/{slug}/reload")
def api_reload_app(slug: str):
    try:
        app_rec = runtime_mgr.load_subapp(slug)
        return {"ok": True, "app": app_rec}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/apps/{slug}/build-apk")
def api_build_apk(slug: str, body: BuildApkRequest = BuildApkRequest()):
    app_rec = registry_db.get_app(slug)
    if not app_rec:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy app '{slug}'")

    base_url = tunnel_mgr.get_preferred_base_url().rstrip("/")
    target_url = (body.target_url or f"{base_url}/apps/{slug}/").strip()
    if not target_url.endswith("/"):
        target_url += "/"

    res = apk_builder.build_apk(
        app_dir=runtime_mgr.get_app_dir(slug),
        slug=slug,
        app_name=app_rec["name"],
        color_hex=app_rec.get("color") or "#6366f1",
        target_url=target_url,
        version_name=app_rec.get("version") or "1.0.0",
    )
    if res.get("ok"):
        runtime_mgr.load_subapp(slug)
    return res


@app.get("/api/apps/{slug}/qr.png")
def api_app_qr(slug: str, kind: str = "apk"):
    base_url = tunnel_mgr.get_preferred_base_url().rstrip("/")
    url = f"{base_url}/apps/{slug}/app.apk" if kind == "apk" else f"{base_url}/apps/{slug}/"
    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png")


@app.delete("/api/apps/{slug}")
def api_delete_app(slug: str):
    runtime_mgr.delete_subapp(slug)
    return {"ok": True, "deleted": slug}


# ---- ICM Runs APIs ----
@app.get("/api/runs")
def api_list_runs():
    return {"runs": registry_db.list_runs(limit=25)}


@app.get("/api/runs/{run_id}")
def api_get_run(run_id: str):
    run = registry_db.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Không tìm thấy phiên ICM.")
    return run


# ---- Settings & Cloudflare Tunnel APIs ----
@app.post("/api/settings/ai")
def api_save_ai_settings(body: AiSettingsRequest):
    saved = icm_engine.save_ai_config(
        provider=body.provider,
        api_key=body.api_key,
        model=body.model,
        base_url=body.base_url,
    )
    return {"ok": True, "ai": saved}


@app.post("/api/settings/cloudflare")
def api_save_cf_settings(body: CloudflareSettingsRequest):
    st = tunnel_mgr.configure(
        account_id=body.account_id,
        worker_public_url=body.worker_public_url,
        worker_secret=body.worker_secret,
        kv_key=body.kv_key,
        kv_api_token=body.kv_api_token,
        kv_namespace_id=body.kv_namespace_id,
        tunnel_token=body.tunnel_token,
        custom_public_url=body.custom_public_url,
    )
    return {"ok": True, "tunnel": st}


@app.post("/api/tunnel/start")
def api_tunnel_start(body: TunnelStartRequest = TunnelStartRequest()):
    return {"ok": True, "tunnel": tunnel_mgr.start(mode=body.mode)}


@app.post("/api/tunnel/stop")
def api_tunnel_stop():
    return {"ok": True, "tunnel": tunnel_mgr.stop()}


# ---- Dynamic Sub-App Hosting (/apps/{slug}/*) ----
@app.get("/apps/{slug}")
def redirect_subapp_root(slug: str):
    return RedirectResponse(url=f"/apps/{slug}/")


@app.get("/apps/{slug}/app.apk")
def download_subapp_apk(slug: str):
    apk_path = runtime_mgr.get_apk_path(slug)
    if not apk_path.is_file():
        raise HTTPException(status_code=404, detail="App này chưa build file .apk. Hãy bấm 'Build APK' trước.")
    return FileResponse(
        path=str(apk_path),
        media_type="application/vnd.android.package-archive",
        filename=f"{slug}.apk",
    )


@app.api_route(
    "/apps/{slug}/api/{subpath:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
)
async def dispatch_subapp_api(slug: str, subpath: str, request: Request):
    sub_api = runtime_mgr.get_api_app(slug)
    if sub_api is None:
        return JSONResponse(
            status_code=404,
            content={"detail": f"Backend API của app '{slug}' chưa sẵn sàng hoặc bị lỗi nạp."},
        )

    # Forward cleanly through ASGI scope directly to the sub-app's isolated FastAPI instance
    sub_scope = dict(request.scope)
    sub_scope["path"] = "/" + subpath.lstrip("/")
    sub_scope["raw_path"] = sub_scope["path"].encode("utf-8")
    sub_scope["root_path"] = ""

    status_code = 500
    response_headers: list[tuple[bytes, bytes]] = []
    body_chunks: list[bytes] = []

    async def send(message):
        nonlocal status_code, response_headers
        if message["type"] == "http.response.start":
            status_code = message["status"]
            response_headers = message.get("headers", [])
        elif message["type"] == "http.response.body":
            chunk = message.get("body", b"")
            if chunk:
                body_chunks.append(chunk)

    await sub_api(sub_scope, request.receive, send)
    headers_dict = {k.decode("latin-1"): v.decode("latin-1") for k, v in response_headers}
    return Response(content=b"".join(body_chunks), status_code=status_code, headers=headers_dict)


@app.get("/apps/{slug}/")
@app.get("/apps/{slug}/{asset_path:path}")
def serve_subapp_web(slug: str, asset_path: str = "index.html"):
    web_dir = runtime_mgr.get_web_dir(slug).resolve()
    if not web_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"App '{slug}' chưa có giao diện Web (04_web/).")

    rel = asset_path.strip("/") or "index.html"
    candidate = (web_dir / rel).resolve()
    try:
        candidate.relative_to(web_dir)
    except ValueError:
        raise HTTPException(status_code=403, detail="Đường dẫn không hợp lệ.")

    if candidate.is_file():
        return FileResponse(str(candidate))
    index_file = web_dir / "index.html"
    if index_file.is_file():
        return FileResponse(str(index_file))
    raise HTTPException(status_code=404, detail="Không tìm thấy 04_web/index.html.")


# ---- Super App Home UI ----
@app.get("/")
def serve_superapp_home():
    return FileResponse(str(STATIC_DIR / "index.html"))


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
