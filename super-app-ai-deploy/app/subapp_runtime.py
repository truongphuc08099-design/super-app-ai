import importlib.util
import json
import re
import shutil
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.registry_db import RegistryDB
from icm_templates.icm_prompts import (
    STANDALONE_PY_TEMPLATE,
    SUBAPP_AGENTS_TEMPLATE,
    SUBAPP_DOCKERFILE_TEMPLATE,
    SUBAPP_RENDER_YAML_TEMPLATE,
)


def slugify(text: str) -> str:
    replacements = {
        "à": "a", "á": "a", "ả": "a", "ã": "a", "ạ": "a",
        "ă": "a", "ằ": "a", "ắ": "a", "ẳ": "a", "ẵ": "a", "ặ": "a",
        "â": "a", "ầ": "a", "ấ": "a", "ẩ": "a", "ẫ": "a", "ậ": "a",
        "đ": "d",
        "è": "e", "é": "e", "ẻ": "e", "ẽ": "e", "ẹ": "e",
        "ê": "e", "ề": "e", "ế": "e", "ể": "e", "ễ": "e", "ệ": "e",
        "ì": "i", "í": "i", "ỉ": "i", "ĩ": "i", "ị": "i",
        "ò": "o", "ó": "o", "ỏ": "o", "õ": "o", "ọ": "o",
        "ô": "o", "ồ": "o", "ố": "o", "ổ": "o", "ỗ": "o", "ộ": "o",
        "ơ": "o", "ờ": "o", "ớ": "o", "ở": "o", "ỡ": "o", "ợ": "o",
        "ù": "u", "ú": "u", "ủ": "u", "ũ": "u", "ụ": "u",
        "ư": "u", "ừ": "u", "ứ": "u", "ử": "u", "ữ": "u", "ự": "u",
        "ỳ": "y", "ý": "y", "ỷ": "y", "ỹ": "y", "ỵ": "y",
    }
    s = text.lower().strip()
    s = "".join(replacements.get(ch, ch) for ch in s)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:40] or f"app-{int(time.time())}"


class SubAppRuntimeManager:
    """Discovers, hot-loads, and isolates sub-apps under apps/<slug>/.

    Each sub-app gets:
    - Its own isolated SQLite DB: apps/<slug>/03_database/app.db
    - Its own mini FastAPI instance loaded from apps/<slug>/02_backend/router.py
    - Its own Web UI served from apps/<slug>/04_web/
    - Its own Android APK served from apps/<slug>/05_mobile/output/<slug>.apk
    """

    def __init__(self, apps_dir: Path, registry: RegistryDB):
        self.apps_dir = apps_dir
        self.apps_dir.mkdir(parents=True, exist_ok=True)
        self.registry = registry
        self._lock = threading.Lock()
        self._mounted_apis: dict[str, FastAPI] = {}

    def get_app_dir(self, slug: str) -> Path:
        return self.apps_dir / slug

    def get_db_path(self, slug: str) -> Path:
        return self.apps_dir / slug / "03_database" / "app.db"

    def get_web_dir(self, slug: str) -> Path:
        return self.apps_dir / slug / "04_web"

    def get_apk_path(self, slug: str) -> Path:
        return self.apps_dir / slug / "05_mobile" / "output" / f"{slug}.apk"

    def get_api_app(self, slug: str) -> Optional[FastAPI]:
        with self._lock:
            return self._mounted_apis.get(slug)

    def ensure_subapp_db_initialized(self, app_dir: Path) -> Path:
        db_dir = app_dir / "03_database"
        db_dir.mkdir(parents=True, exist_ok=True)
        db_path = db_dir / "app.db"
        schema_path = db_dir / "schema.sql"
        if schema_path.is_file():
            sql = schema_path.read_text(encoding="utf-8")
            if sql.strip():
                with sqlite3.connect(str(db_path)) as conn:
                    conn.executescript(sql)
                    conn.commit()
        return db_path

    def load_subapp(self, slug: str) -> dict[str, Any]:
        app_dir = self.apps_dir / slug
        manifest_path = app_dir / "manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Không tìm thấy manifest.json cho app '{slug}'")

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        name = manifest.get("name") or slug
        description = manifest.get("description") or ""
        icon = manifest.get("icon") or "🧩"
        color = manifest.get("color") or "#6366f1"
        version = manifest.get("version") or "1.0.0"
        source_mode = manifest.get("source_mode") or "antigravity"
        has_mobile = bool(manifest.get("has_mobile", True))

        apk_path = self.get_apk_path(slug)
        apk_ready = apk_path.is_file()
        apk_size = apk_path.stat().st_size if apk_ready else 0
        apk_built_at = (
            time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(apk_path.stat().st_mtime))
            if apk_ready
            else ""
        )

        status = "ready"
        last_error = ""
        router_path = app_dir / "02_backend" / "router.py"

        try:
            db_path = self.ensure_subapp_db_initialized(app_dir)
            if router_path.is_file():
                mod_name = f"superapp_sub_{slug.replace('-', '_')}_{int(time.time() * 1000)}"
                spec = importlib.util.spec_from_file_location(mod_name, str(router_path))
                if not spec or not spec.loader:
                    raise RuntimeError("Không thể tải module router.py")
                module = importlib.util.module_from_spec(spec)
                sys.modules[mod_name] = module
                spec.loader.exec_module(module)

                if not hasattr(module, "create_router"):
                    raise RuntimeError("router.py thiếu hàm create_router(db_path: Path) -> APIRouter")

                router = module.create_router(db_path)
                if not isinstance(router, APIRouter):
                    raise RuntimeError("create_router() phải trả về fastapi.APIRouter")

                mini_app = FastAPI(title=f"{name} API")
                mini_app.add_middleware(
                    CORSMiddleware,
                    allow_origins=["*"],
                    allow_methods=["*"],
                    allow_headers=["*"],
                )
                mini_app.include_router(router)

                with self._lock:
                    self._mounted_apis[slug] = mini_app
            else:
                status = "skeleton"
                last_error = "Chưa có 02_backend/router.py (đang ở trạng thái khung ICM chờ xây dựng)."
                with self._lock:
                    self._mounted_apis.pop(slug, None)
        except Exception as exc:
            status = "error"
            last_error = str(exc)
            with self._lock:
                self._mounted_apis.pop(slug, None)

        return self.registry.upsert_app(
            slug=slug,
            name=name,
            description=description,
            icon=icon,
            color=color,
            version=version,
            source_mode=source_mode,
            has_mobile=has_mobile,
            apk_ready=apk_ready,
            apk_size_bytes=apk_size,
            apk_built_at=apk_built_at,
            status=status,
            last_error=last_error,
        )

    def scan_all(self) -> list[dict[str, Any]]:
        valid_slugs: set[str] = set()
        results: list[dict[str, Any]] = []
        if self.apps_dir.is_dir():
            for child in sorted(self.apps_dir.iterdir()):
                if child.is_dir() and (child / "manifest.json").is_file():
                    valid_slugs.add(child.name)
                    try:
                        results.append(self.load_subapp(child.name))
                    except Exception:
                        pass
        self.registry.prune_missing_slugs(valid_slugs)
        with self._lock:
            for existing_slug in list(self._mounted_apis.keys()):
                if existing_slug not in valid_slugs:
                    self._mounted_apis.pop(existing_slug, None)
        return self.registry.list_apps()

    def write_standalone_deploy_files(self, app_dir: Path, slug: str, name: str) -> None:
        (app_dir / "standalone.py").write_text(
            STANDALONE_PY_TEMPLATE.format(name=name), encoding="utf-8"
        )
        (app_dir / "Dockerfile").write_text(SUBAPP_DOCKERFILE_TEMPLATE, encoding="utf-8")
        (app_dir / "render.yaml").write_text(
            SUBAPP_RENDER_YAML_TEMPLATE.format(slug=slug), encoding="utf-8"
        )

    def scaffold_icm_skeleton(
        self,
        *,
        name: str,
        prompt: str,
        slug: Optional[str] = None,
        icon: str = "✨",
        color: str = "#6366f1",
        has_mobile: bool = True,
        source_mode: str = "antigravity",
    ) -> dict[str, Any]:
        final_slug = slugify(slug or name)
        app_dir = self.apps_dir / final_slug
        for sub in ("01_spec", "02_backend", "03_database", "04_web", "05_mobile/output", "06_verify"):
            (app_dir / sub).mkdir(parents=True, exist_ok=True)

        manifest = {
            "slug": final_slug,
            "name": name.strip() or final_slug,
            "description": prompt.strip()[:160],
            "icon": icon,
            "color": color,
            "version": "1.0.0",
            "source_mode": source_mode,
            "has_mobile": has_mobile,
        }
        (app_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (app_dir / "AGENTS.md").write_text(
            SUBAPP_AGENTS_TEMPLATE.format(name=manifest["name"], slug=final_slug),
            encoding="utf-8",
        )
        (app_dir / "01_spec" / "user_prompt.txt").write_text(prompt.strip() + "\n", encoding="utf-8")
        self.write_standalone_deploy_files(app_dir, final_slug, manifest["name"])

        app_record = self.load_subapp(final_slug)
        antigravity_prompt = self.build_antigravity_prompt(final_slug, manifest["name"], prompt)
        return {
            "app": app_record,
            "app_dir": str(app_dir),
            "antigravity_prompt": antigravity_prompt,
        }

    def build_antigravity_prompt(self, slug: str, name: str, user_request: str) -> str:
        app_dir = self.apps_dir / slug
        return (
            f"Hãy đóng vai ICM Architect (Cách 3) để xây dựng/cập nhật app con `{name}` (`{slug}`) "
            f"tại thư mục `{app_dir}` theo đúng quy chuẩn trong `{self.apps_dir.parent / 'AGENTS.md'}`.\n\n"
            f"Yêu cầu tính năng:\n{user_request.strip()}\n\n"
            f"Các bước ICM bắt buộc:\n"
            f"1. Cập nhật `01_spec/spec.md` và `manifest.json`.\n"
            f"2. Viết `03_database/schema.sql` (CSDL SQLite riêng `03_database/app.db` dùng chung Web + Mobile).\n"
            f"3. Viết `02_backend/router.py` có `create_router(db_path: Path) -> APIRouter` và `GET /health`.\n"
            f"4. Viết `04_web/index.html` mobile-first (mọi fetch dùng `./api/...`).\n"
            f"5. Kiểm tra tất cả các bước hoạt động sạch và ghi `06_verify/verify_report.json`."
        )

    def get_app_details(self, slug: str) -> dict[str, Any]:
        app_record = self.registry.get_app(slug)
        if not app_record:
            raise FileNotFoundError(f"Không tìm thấy app '{slug}'")
        app_dir = self.apps_dir / slug
        db_path = self.get_db_path(slug)
        db_tables: list[dict[str, Any]] = []
        if db_path.is_file():
            try:
                with sqlite3.connect(str(db_path)) as conn:
                    rows = conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchall()
                    for (tname,) in rows:
                        cnt = conn.execute(f'SELECT COUNT(*) FROM "{tname}"').fetchone()[0]
                        db_tables.append({"table": tname, "rows": cnt})
            except Exception:
                pass

        spec_md = ""
        spec_path = app_dir / "01_spec" / "spec.md"
        if spec_path.is_file():
            spec_md = spec_path.read_text(encoding="utf-8")

        verify_report = {}
        verify_path = app_dir / "06_verify" / "verify_report.json"
        if verify_path.is_file():
            try:
                verify_report = json.loads(verify_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        icm_folders = {
            "01_spec": (app_dir / "01_spec" / "spec.md").is_file(),
            "02_backend": (app_dir / "02_backend" / "router.py").is_file(),
            "03_database": db_path.is_file(),
            "04_web": (app_dir / "04_web" / "index.html").is_file(),
            "05_mobile": self.get_apk_path(slug).is_file(),
            "06_verify": verify_path.is_file(),
        }

        return {
            **app_record,
            "app_dir": str(app_dir),
            "db_path": str(db_path),
            "db_size_bytes": db_path.stat().st_size if db_path.is_file() else 0,
            "db_tables": db_tables,
            "icm_folders": icm_folders,
            "spec_md": spec_md,
            "verify_report": verify_report,
            "has_standalone_deploy": (app_dir / "Dockerfile").is_file() and (app_dir / "render.yaml").is_file(),
            "antigravity_edit_prompt": self.build_antigravity_prompt(
                slug, app_record["name"], "(Nhập thêm tính năng hoặc chỉnh sửa bạn muốn tại đây)"
            ),
        }

    def delete_subapp(self, slug: str) -> None:
        with self._lock:
            self._mounted_apis.pop(slug, None)
        app_dir = self.apps_dir / slug
        if app_dir.is_dir():
            shutil.rmtree(app_dir, ignore_errors=True)
        self.registry.delete_app(slug)
