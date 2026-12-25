"""Standalone launcher so this sub-app can be deployed independently on Render / Hugging Face Spaces."""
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

app = FastAPI(title="Quản lý Thu Chi")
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
