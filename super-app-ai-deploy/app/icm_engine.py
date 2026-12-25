import ast
import importlib.util
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

import httpx
from dotenv import dotenv_values
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from app.apk_builder import AndroidApkBuilder
from app.registry_db import RegistryDB
from app.subapp_runtime import SubAppRuntimeManager, slugify
from app.tunnel import CloudflareTunnelManager
from icm_templates.icm_prompts import (
    SUBAPP_AGENTS_TEMPLATE,
    prompt_step_01_spec,
    prompt_step_02_schema,
    prompt_step_03_backend,
    prompt_step_04_web,
)


def _extract_code_block(text: str, lang: str = "") -> str:
    if lang:
        m = re.search(rf"```{lang}\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
        if m:
            return m.group(1).strip()
    m = re.search(r"```[a-zA-Z0-9_-]*\s*(.*?)```", text, re.DOTALL)
    if m:
        return m.group(1).strip()
    return text.strip()


def _extract_json_object(text: str) -> dict[str, Any]:
    raw = _extract_code_block(text, "json")
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        raw = raw[start : end + 1]
    return json.loads(raw)


class ICMAppBuilderEngine:
    """Mode 1 AI Engine: 6-step ICM Architect builder with strict step isolation & checkpoint gates."""

    def __init__(
        self,
        project_dir: Path,
        registry: RegistryDB,
        runtime: SubAppRuntimeManager,
        apk_builder: AndroidApkBuilder,
        tunnel: CloudflareTunnelManager,
    ):
        self.project_dir = project_dir
        self.env_path = project_dir / ".env"
        self.registry = registry
        self.runtime = runtime
        self.apk_builder = apk_builder
        self.tunnel = tunnel

    def get_ai_config(self) -> dict[str, str]:
        env_data = dotenv_values(self.env_path) if self.env_path.is_file() else {}
        saved = self.registry.get_all_settings()

        provider = (
            saved.get("ai_provider")
            or os.environ.get("AI_PROVIDER")
            or env_data.get("AI_PROVIDER")
            or "gemini"
        ).strip()
        api_key = (
            saved.get("ai_api_key")
            or os.environ.get("AI_API_KEY")
            or env_data.get("AI_API_KEY")
            or ""
        ).strip()
        model = (
            saved.get("ai_model")
            or os.environ.get("AI_MODEL")
            or env_data.get("AI_MODEL")
            or ("gemini-2.5-flash" if provider == "gemini" else "gpt-4o-mini")
        ).strip()
        base_url = (
            saved.get("ai_base_url")
            or os.environ.get("AI_BASE_URL")
            or env_data.get("AI_BASE_URL")
            or ""
        ).strip().rstrip("/")
        return {
            "provider": provider,
            "api_key": api_key,
            "model": model,
            "base_url": base_url,
            "configured": bool(api_key or (provider == "openai_compatible" and "127.0.0.1" in base_url)),
        }

    def save_ai_config(
        self,
        *,
        provider: str,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> dict[str, Any]:
        current = self.get_ai_config()
        next_provider = (provider or current["provider"]).strip()
        next_key = api_key.strip() if (api_key is not None and api_key.strip()) else current["api_key"]
        next_model = (model or current["model"]).strip()
        next_base = base_url.strip().rstrip("/") if base_url is not None else current["base_url"]
        self.registry.set_settings(
            {
                "ai_provider": next_provider,
                "ai_api_key": next_key,
                "ai_model": next_model,
                "ai_base_url": next_base,
            }
        )
        cfg = self.get_ai_config()
        return {
            "provider": cfg["provider"],
            "model": cfg["model"],
            "base_url": cfg["base_url"],
            "has_api_key": bool(cfg["api_key"]),
            "configured": cfg["configured"],
        }

    def _call_llm(self, prompt: str) -> str:
        cfg = self.get_ai_config()
        provider = cfg["provider"]
        api_key = cfg["api_key"]
        model = cfg["model"]
        base_url = cfg["base_url"]

        if not cfg["configured"]:
            raise RuntimeError(
                "Chưa cấu hình AI API Key. Hãy vào mục Cài đặt -> AI Engine (Cách 1) để dán Gemini API Key (miễn phí tại aistudio.google.com)."
            )

        if provider == "gemini":
            endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            payload = {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.2},
            }
            with httpx.Client(timeout=120) as client:
                resp = client.post(
                    endpoint,
                    json=payload,
                    headers={
                        "Content-Type": "application/json",
                        "x-goog-api-key": api_key,
                    },
                )
            if resp.status_code != 200:
                raise RuntimeError(f"Gemini API lỗi HTTP {resp.status_code}: {resp.text[:350]}")
            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                raise RuntimeError("Gemini API không trả về nội dung nào.")
            parts = candidates[0].get("content", {}).get("parts", [])
            return "".join(p.get("text", "") for p in parts).strip()

        # OpenAI-compatible (OpenAI, OpenRouter, Groq, DeepSeek, Ollama)
        root = base_url or "https://api.openai.com/v1"
        endpoint = f"{root}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": "Bạn là chuyên gia phần mềm tuân thủ nghiêm ngặt quy trình ICM Architect."},
                {"role": "user", "content": prompt},
            ],
        }
        with httpx.Client(timeout=120) as client:
            resp = client.post(endpoint, json=payload, headers=headers)
        if resp.status_code != 200:
            raise RuntimeError(f"AI API lỗi HTTP {resp.status_code}: {resp.text[:350]}")
        data = resp.json()
        return data["choices"][0]["message"]["content"].strip()

    def start_build(
        self,
        *,
        app_name: str,
        prompt: str,
        slug: Optional[str] = None,
        build_mobile_apk: bool = True,
    ) -> dict[str, Any]:
        cfg = self.get_ai_config()
        if not cfg["configured"]:
            raise RuntimeError(
                "Chưa nhập AI API Key (Cách 1). Vào phần Cài đặt dán Gemini API Key hoặc chuyển sang Cách 3 (Antigravity)."
            )

        final_slug = slugify(slug or app_name)
        run_id = uuid.uuid4().hex[:10]
        initial_steps = [
            {"id": "01_spec", "title": "01. Đặc tả & Manifest", "status": "pending", "note": ""},
            {"id": "03_database", "title": "02. CSDL SQLite riêng + Kiểm tra", "status": "pending", "note": ""},
            {"id": "02_backend", "title": "03. Backend API + Kiểm tra", "status": "pending", "note": ""},
            {"id": "04_web", "title": "04. Giao diện Web/Mobile + Kiểm tra", "status": "pending", "note": ""},
            {"id": "05_mobile", "title": "05. Xuất APK & gói Cloud", "status": "pending", "note": ""},
            {"id": "06_verify", "title": "06. Nạp vào Super App & Nghiệm thu", "status": "pending", "note": ""},
        ]
        run = self.registry.create_run(
            run_id=run_id,
            slug=final_slug,
            app_name=app_name.strip() or final_slug,
            prompt=prompt.strip(),
            action="create",
            engine=f"api_icm ({cfg['provider']}/{cfg['model']})",
            steps=initial_steps,
        )

        t = threading.Thread(
            target=self._execute_icm_pipeline,
            args=(run_id, final_slug, app_name.strip() or final_slug, prompt.strip(), build_mobile_apk, initial_steps),
            daemon=True,
        )
        t.start()
        return run

    def _set_step(
        self,
        run_id: str,
        steps: list[dict[str, Any]],
        step_id: str,
        status: str,
        note: str = "",
    ) -> None:
        for s in steps:
            if s["id"] == step_id:
                s["status"] = status
                if note:
                    s["note"] = note
        self.registry.update_run(run_id, current_step=step_id, steps=steps)

    def _execute_icm_pipeline(
        self,
        run_id: str,
        slug: str,
        app_name: str,
        user_prompt: str,
        build_mobile_apk: bool,
        steps: list[dict[str, Any]],
    ) -> None:
        app_dir = self.runtime.get_app_dir(slug)
        for sub in ("01_spec", "02_backend", "03_database", "04_web", "05_mobile/output", "06_verify"):
            (app_dir / sub).mkdir(parents=True, exist_ok=True)

        verify_summary: dict[str, Any] = {"slug": slug, "run_id": run_id, "gates": {}}

        try:
            # === STEP 01: SPEC & MANIFEST ===
            self._set_step(run_id, steps, "01_spec", "running", "Đang tạo đặc tả kỹ thuật...")
            raw_spec = self._call_llm(prompt_step_01_spec(slug, app_name, user_prompt))
            spec_obj = _extract_json_object(raw_spec)
            final_name = (spec_obj.get("name") or app_name).strip()
            description = (spec_obj.get("description") or user_prompt[:140]).strip()
            icon = (spec_obj.get("icon") or "🧩").strip()
            color = (spec_obj.get("color") or "#6366f1").strip()
            spec_md = (spec_obj.get("spec_markdown") or "").strip()
            if not spec_md:
                raise RuntimeError("Cửa kiểm tra 01 thất bại: thiếu spec_markdown.")

            (app_dir / "01_spec" / "spec.md").write_text(spec_md + "\n", encoding="utf-8")
            (app_dir / "01_spec" / "user_prompt.txt").write_text(user_prompt + "\n", encoding="utf-8")
            manifest = {
                "slug": slug,
                "name": final_name,
                "description": description,
                "icon": icon,
                "color": color,
                "version": "1.0.0",
                "source_mode": "api_icm",
                "has_mobile": build_mobile_apk,
            }
            (app_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            (app_dir / "AGENTS.md").write_text(
                SUBAPP_AGENTS_TEMPLATE.format(name=final_name, slug=slug), encoding="utf-8"
            )
            verify_summary["gates"]["01_spec"] = "PASS"
            self._set_step(run_id, steps, "01_spec", "done", "Đạt cửa kiểm tra 01 (spec.md + manifest.json)")

            # === STEP 02: ISOLATED SQLITE SCHEMA + CHECKPOINT ===
            self._set_step(run_id, steps, "03_database", "running", "Đang thiết kế CSDL SQLite riêng...")
            schema_sql = ""
            db_path = app_dir / "03_database" / "app.db"
            last_sql_err = ""
            for attempt in range(3):
                p = prompt_step_02_schema(slug, spec_md)
                if last_sql_err:
                    p += f"\n\nLần trước bị lỗi SQLite sau, hãy sửa dứt điểm:\n{last_sql_err}"
                schema_sql = _extract_code_block(self._call_llm(p), "sql")
                try:
                    if db_path.is_file():
                        db_path.unlink()
                    with sqlite3.connect(str(db_path)) as conn:
                        conn.executescript(schema_sql)
                        conn.commit()
                    last_sql_err = ""
                    break
                except Exception as exc:
                    last_sql_err = str(exc)
            if last_sql_err:
                raise RuntimeError(f"Cửa kiểm tra 02 (SQLite) thất bại: {last_sql_err}")
            (app_dir / "03_database" / "schema.sql").write_text(schema_sql + "\n", encoding="utf-8")
            verify_summary["gates"]["03_database"] = "PASS"
            self._set_step(run_id, steps, "03_database", "done", "Đạt cửa kiểm tra 02 (CSDL app.db đã khởi tạo)")

            # === STEP 03: BACKEND ROUTER + SYNTAX & SMOKE-TEST CHECKPOINT ===
            self._set_step(run_id, steps, "02_backend", "running", "Đang sinh Backend FastAPI & kiểm thử...")
            backend_code = ""
            last_py_err = ""
            router_path = app_dir / "02_backend" / "router.py"
            for attempt in range(3):
                p = prompt_step_03_backend(slug, spec_md, schema_sql)
                if last_py_err:
                    p += f"\n\nLần trước thất bại ở cửa kiểm tra Backend với lỗi:\n{last_py_err}\nHãy trả về lại toàn bộ router.py đã sửa."
                backend_code = _extract_code_block(self._call_llm(p), "python")
                try:
                    ast.parse(backend_code)
                    router_path.write_text(backend_code + "\n", encoding="utf-8")
                    spec = importlib.util.spec_from_file_location(f"chk_{slug}_{attempt}", str(router_path))
                    assert spec and spec.loader
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    if not hasattr(mod, "create_router"):
                        raise RuntimeError("Thiếu hàm create_router(db_path: Path)")
                    r = mod.create_router(db_path)
                    if not isinstance(r, APIRouter):
                        raise RuntimeError("create_router không trả về APIRouter")
                    test_app = FastAPI()
                    test_app.include_router(r)
                    client = TestClient(test_app)
                    resp = client.get("/health")
                    if resp.status_code != 200:
                        raise RuntimeError(f"GET /health trả HTTP {resp.status_code}")
                    last_py_err = ""
                    break
                except Exception as exc:
                    last_py_err = str(exc)
            if last_py_err:
                raise RuntimeError(f"Cửa kiểm tra 03 (Backend) thất bại: {last_py_err}")
            verify_summary["gates"]["02_backend"] = "PASS"
            self._set_step(run_id, steps, "02_backend", "done", "Đạt cửa kiểm tra 03 (GET /health = 200 OK)")

            # === STEP 04: WEB / MOBILE UI + CHECKPOINT ===
            self._set_step(run_id, steps, "04_web", "running", "Đang xây giao diện Web & Mobile...")
            html_code = _extract_code_block(
                self._call_llm(prompt_step_04_web(slug, final_name, color, spec_md, backend_code)),
                "html",
            )
            if "<html" not in html_code.lower() or "</html>" not in html_code.lower():
                raise RuntimeError("Cửa kiểm tra 04 thất bại: file HTML không đầy đủ thẻ <html>...</html>.")
            (app_dir / "04_web" / "index.html").write_text(html_code + "\n", encoding="utf-8")
            verify_summary["gates"]["04_web"] = "PASS"
            self._set_step(run_id, steps, "04_web", "done", "Đạt cửa kiểm tra 04 (04_web/index.html sẵn sàng)")

            # === STEP 05: MOBILE APK + STANDALONE CLOUD FILES ===
            self._set_step(run_id, steps, "05_mobile", "running", "Đang tạo gói Render/Docker và biên dịch APK...")
            self.runtime.write_standalone_deploy_files(app_dir, slug, final_name)
            apk_note = "Đã tạo gói Dockerfile/render.yaml."
            if build_mobile_apk:
                target_url = f"{self.tunnel.get_preferred_base_url().rstrip('/')}/apps/{slug}/"
                apk_res = self.apk_builder.build_apk(
                    app_dir=app_dir,
                    slug=slug,
                    app_name=final_name,
                    color_hex=color,
                    target_url=target_url,
                )
                if apk_res.get("ok"):
                    size_kb = max(1, int(apk_res["size_bytes"] // 1024))
                    apk_note = f"Build thành công {slug}.apk ({size_kb} KB) + gói Cloud."
                    verify_summary["gates"]["05_mobile_apk"] = "PASS"
                else:
                    apk_note = f"Gói Cloud OK; APK chưa build được: {apk_res.get('error', '')[:120]}"
                    verify_summary["gates"]["05_mobile_apk"] = f"SKIPPED: {apk_res.get('error', '')[:120]}"
            self._set_step(run_id, steps, "05_mobile", "done", apk_note)

            # === STEP 06: HOT-MOUNT INTO SUPER APP & VERIFY ===
            self._set_step(run_id, steps, "06_verify", "running", "Đang nạp vào Màn hình chính Super App...")
            record = self.runtime.load_subapp(slug)
            if record.get("status") != "ready":
                raise RuntimeError(f"Nạp vào Super App thất bại: {record.get('last_error')}")
            verify_summary["gates"]["06_verify"] = "PASS"
            verify_summary["completed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            (app_dir / "06_verify" / "verify_report.json").write_text(
                json.dumps(verify_summary, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            self._set_step(run_id, steps, "06_verify", "done", "Hoàn tất! Đã ghim lên Màn hình chính.")
            self.registry.update_run(run_id, status="completed", steps=steps, finished=True)

        except Exception as exc:
            err_msg = str(exc)
            for s in steps:
                if s["status"] == "running":
                    s["status"] = "failed"
                    s["note"] = err_msg[:220]
            self.registry.update_run(
                run_id,
                status="failed",
                steps=steps,
                error_message=err_msg,
                finished=True,
            )
