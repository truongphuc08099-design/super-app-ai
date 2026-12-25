import atexit
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import httpx
from dotenv import dotenv_values

CLOUDFLARE_ACCOUNT_ID_DEFAULT = "fb8c4363e2fa1b0124ca84a9c99530ee"
CLOUDFLARE_KV_KEY_DEFAULT = "superapp_url"
CLOUDFLARE_WORKER_SECRET_DEFAULT = "superapp2026"
TRY_CLOUDFLARE_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")


def detect_lan_ip() -> str:
    """Detect local LAN IPv4 so phones on the same Wi-Fi can access Super App + APKs even without Cloudflare."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(1.0)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


class CloudflareTunnelManager:
    """Manages cloudflared.exe + automatic Cloudflare Workers KV sync for a single permanent Super App URL."""

    def __init__(self, project_dir: Path, port: int = 8080):
        self.project_dir = project_dir
        self.env_path = project_dir / ".env"
        self.port = port

        self._lock = threading.RLock()
        self._proc: Optional[subprocess.Popen] = None
        self._reader_thread: Optional[threading.Thread] = None
        self._logs: deque[str] = deque(maxlen=80)

        self.mode: str = "off"  # "off" | "quick" | "named"
        self.status: str = "stopped"  # "stopped" | "starting" | "running" | "error"
        self.public_url: Optional[str] = None
        self.last_error: Optional[str] = None
        self.started_at: Optional[float] = None

        self.account_id: str = CLOUDFLARE_ACCOUNT_ID_DEFAULT
        self.tunnel_token: str = ""
        self.custom_public_url: str = ""

        self.kv_api_token: str = ""
        self.kv_namespace_id: str = ""
        self.kv_key: str = CLOUDFLARE_KV_KEY_DEFAULT
        self.worker_public_url: str = ""
        self.worker_update_secret: str = CLOUDFLARE_WORKER_SECRET_DEFAULT
        self.kv_sync_status: str = "unconfigured"
        self.kv_sync_error: Optional[str] = None
        self.kv_last_synced_url: Optional[str] = None

        self.load_env()
        atexit.register(self.stop)

    def find_cloudflared(self) -> Optional[str]:
        candidates = [
            self.project_dir / "cloudflared.exe",
            self.project_dir / "cloudflared",
        ]
        for path in candidates:
            if path.is_file():
                return str(path)
        return shutil.which("cloudflared") or shutil.which("cloudflared.exe")

    def load_env(self) -> None:
        env_data = dotenv_values(self.env_path) if self.env_path.is_file() else {}
        self.account_id = (
            os.environ.get("CLOUDFLARE_ACCOUNT_ID")
            or env_data.get("CLOUDFLARE_ACCOUNT_ID")
            or CLOUDFLARE_ACCOUNT_ID_DEFAULT
        ).strip()
        self.tunnel_token = (
            os.environ.get("CLOUDFLARE_TUNNEL_TOKEN")
            or env_data.get("CLOUDFLARE_TUNNEL_TOKEN")
            or ""
        ).strip()
        self.custom_public_url = (
            os.environ.get("PUBLIC_BASE_URL")
            or env_data.get("PUBLIC_BASE_URL")
            or ""
        ).strip().rstrip("/")
        self.kv_api_token = (
            os.environ.get("CF_KV_API_TOKEN")
            or env_data.get("CF_KV_API_TOKEN")
            or ""
        ).strip()
        self.kv_namespace_id = (
            os.environ.get("CF_KV_NAMESPACE_ID")
            or env_data.get("CF_KV_NAMESPACE_ID")
            or ""
        ).strip()
        self.kv_key = (
            os.environ.get("CF_KV_KEY")
            or env_data.get("CF_KV_KEY")
            or CLOUDFLARE_KV_KEY_DEFAULT
        ).strip()
        self.worker_public_url = (
            os.environ.get("CF_WORKER_URL")
            or env_data.get("CF_WORKER_URL")
            or ""
        ).strip().rstrip("/")
        self.worker_update_secret = (
            os.environ.get("CF_WORKER_SECRET")
            or env_data.get("CF_WORKER_SECRET")
            or CLOUDFLARE_WORKER_SECRET_DEFAULT
        ).strip()

    def _merge_env_file(self, updates: dict[str, str]) -> None:
        existing = dotenv_values(self.env_path) if self.env_path.is_file() else {}
        merged: dict[str, str] = {k: (v or "") for k, v in existing.items()}
        merged.update(updates)
        lines = [f"{k}={v}" for k, v in merged.items()]
        self.env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def configure(
        self,
        *,
        account_id: Optional[str] = None,
        worker_public_url: Optional[str] = None,
        worker_secret: Optional[str] = None,
        kv_key: Optional[str] = None,
        kv_api_token: Optional[str] = None,
        kv_namespace_id: Optional[str] = None,
        tunnel_token: Optional[str] = None,
        custom_public_url: Optional[str] = None,
    ) -> dict:
        with self._lock:
            if account_id is not None and account_id.strip():
                self.account_id = account_id.strip()
            if worker_public_url is not None:
                self.worker_public_url = worker_public_url.strip().rstrip("/")
            if worker_secret is not None and worker_secret.strip():
                self.worker_update_secret = worker_secret.strip()
            if kv_key is not None and kv_key.strip():
                self.kv_key = kv_key.strip()
            if kv_api_token is not None and kv_api_token.strip():
                self.kv_api_token = kv_api_token.strip()
            if kv_namespace_id is not None:
                self.kv_namespace_id = kv_namespace_id.strip()
            if tunnel_token is not None:
                self.tunnel_token = tunnel_token.strip()
            if custom_public_url is not None:
                self.custom_public_url = custom_public_url.strip().rstrip("/")

            self._merge_env_file(
                {
                    "CLOUDFLARE_ACCOUNT_ID": self.account_id,
                    "CLOUDFLARE_TUNNEL_TOKEN": self.tunnel_token,
                    "PUBLIC_BASE_URL": self.custom_public_url,
                    "CF_KV_API_TOKEN": self.kv_api_token,
                    "CF_KV_NAMESPACE_ID": self.kv_namespace_id,
                    "CF_KV_KEY": self.kv_key,
                    "CF_WORKER_URL": self.worker_public_url,
                    "CF_WORKER_SECRET": self.worker_update_secret,
                }
            )
            current_url = self.public_url

        if current_url and self.mode == "quick":
            self.sync_url_to_kv(current_url)
        return self.get_status()

    def sync_url_to_kv(self, target_url: str) -> bool:
        with self._lock:
            worker_url = self.worker_public_url
            worker_secret = self.worker_update_secret
            token = self.kv_api_token
            ns_id = self.kv_namespace_id
            key = self.kv_key
            acct = self.account_id

        if worker_url:
            update_endpoint = f"{worker_url.rstrip('/')}/__update_tunnel"
            try:
                with httpx.Client(timeout=15, follow_redirects=True) as client:
                    resp = client.post(
                        update_endpoint,
                        content=target_url.encode("utf-8"),
                        headers={
                            "x-update-secret": worker_secret,
                            "Content-Type": "text/plain; charset=utf-8",
                        },
                    )
                if resp.status_code == 200:
                    with self._lock:
                        self.kv_sync_status = "synced"
                        self.kv_sync_error = None
                        self.kv_last_synced_url = target_url
                        self._logs.append(f"[WORKER KV SYNC] Đã đồng bộ {target_url}")
                    return True
                if not token:
                    err_msg = f"Worker HTTP {resp.status_code}: {resp.text[:200]}"
                    with self._lock:
                        self.kv_sync_status = "error"
                        self.kv_sync_error = err_msg
                        self._logs.append(f"[WORKER KV SYNC ERROR] {err_msg}")
                    return False
            except Exception as exc:
                if not token:
                    err_msg = f"Không gọi được Worker {update_endpoint}: {exc}"
                    with self._lock:
                        self.kv_sync_status = "error"
                        self.kv_sync_error = err_msg
                        self._logs.append(f"[WORKER KV SYNC ERROR] {err_msg}")
                    return False

        if not token or not ns_id or not key:
            with self._lock:
                self.kv_sync_status = "unconfigured"
                self.kv_sync_error = None
            return False

        endpoint = (
            f"https://api.cloudflare.com/client/v4/accounts/{acct}"
            f"/storage/kv/namespaces/{ns_id}/values/{quote(key, safe='')}"
        )
        try:
            with httpx.Client(timeout=15) as client:
                resp = client.put(
                    endpoint,
                    content=target_url.encode("utf-8"),
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "text/plain; charset=utf-8",
                    },
                )
            if resp.status_code == 200:
                with self._lock:
                    self.kv_sync_status = "synced"
                    self.kv_sync_error = None
                    self.kv_last_synced_url = target_url
                    self._logs.append(f"[KV SYNC] Đã cập nhật {key} = {target_url}")
                return True
            err_msg = f"Cloudflare KV API HTTP {resp.status_code}: {resp.text[:200]}"
            with self._lock:
                self.kv_sync_status = "error"
                self.kv_sync_error = err_msg
            return False
        except Exception as exc:
            with self._lock:
                self.kv_sync_status = "error"
                self.kv_sync_error = f"Lỗi KV API: {exc}"
            return False

    def _consume_output(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        try:
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                sync_target: Optional[str] = None
                with self._lock:
                    self._logs.append(line)
                    if self.mode == "quick":
                        match = TRY_CLOUDFLARE_RE.search(line)
                        if match:
                            found_url = match.group(0)
                            is_new = found_url != self.public_url
                            self.public_url = found_url
                            self.status = "running"
                            self.last_error = None
                            if is_new and (self.worker_public_url or self.kv_api_token):
                                sync_target = found_url
                    elif self.mode == "named":
                        if "Registered tunnel connection" in line or "Connected to" in line:
                            self.status = "running"
                            self.last_error = None
                            if self.custom_public_url:
                                self.public_url = self.custom_public_url
                    if "ERR " in line and ("failed" in line.lower() or "error" in line.lower()):
                        self.last_error = line[-240:]

                if sync_target:
                    threading.Thread(
                        target=self.sync_url_to_kv,
                        args=(sync_target,),
                        daemon=True,
                    ).start()
        finally:
            code = proc.poll()
            with self._lock:
                if self._proc is proc:
                    if self.status != "stopped":
                        self.status = "error" if (code not in (0, None)) else "stopped"
                        if code not in (0, None) and not self.last_error:
                            self.last_error = f"cloudflared exited with code {code}"
                    self._proc = None

    def start(self, mode: str = "quick") -> dict:
        exe = self.find_cloudflared()
        if not exe:
            self.status = "error"
            self.last_error = "Không tìm thấy cloudflared.exe."
            return self.get_status()

        self.stop()
        with self._lock:
            self._logs.clear()
            self.last_error = None
            self.public_url = None
            self.started_at = time.time()

            if mode == "named" and self.tunnel_token:
                cmd = [exe, "tunnel", "--no-autoupdate", "run", "--token", self.tunnel_token]
                self.mode = "named"
                self.public_url = self.custom_public_url or None
            else:
                cmd = [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"]
                self.mode = "quick"

            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    creationflags=creationflags,
                )
            except OSError as exc:
                self.mode = "off"
                self.status = "error"
                self.last_error = f"Không thể khởi chạy cloudflared.exe: {exc}"
                return self.get_status()

            self._proc = proc
            self.status = "starting"
            self._reader_thread = threading.Thread(
                target=self._consume_output,
                args=(proc,),
                daemon=True,
            )
            self._reader_thread.start()

        deadline = time.time() + 12.0
        while time.time() < deadline:
            with self._lock:
                if self.status in ("running", "error", "stopped"):
                    break
            time.sleep(0.25)

        return self.get_status()

    def stop(self) -> dict:
        with self._lock:
            proc = self._proc
            self._proc = None
            self.status = "stopped"
            self.mode = "off"
            self.public_url = None
            self.last_error = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=4)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        return self.get_status()

    def get_preferred_base_url(self) -> str:
        """Returns best reachable base URL for Mobile APKs:
        1) Fixed Cloudflare Worker URL (if configured)
        2) Custom Named Tunnel public URL
        3) Active Quick Tunnel URL
        4) Local LAN IP URL (http://<lan-ip>:<port>)
        """
        with self._lock:
            if self.worker_public_url:
                return self.worker_public_url
            if self.custom_public_url:
                return self.custom_public_url
            if self.public_url:
                return self.public_url
        lan_ip = detect_lan_ip()
        return f"http://{lan_ip}:{self.port}"

    def get_status(self) -> dict:
        exe = self.find_cloudflared()
        lan_ip = detect_lan_ip()
        with self._lock:
            running = self._proc is not None and self._proc.poll() is None
            return {
                "cloudflared_found": bool(exe),
                "mode": self.mode,
                "status": self.status if running or self.status == "error" else "stopped",
                "public_url": self.public_url,
                "preferred_base_url": self.get_preferred_base_url(),
                "lan_url": f"http://{lan_ip}:{self.port}",
                "worker_public_url": self.worker_public_url,
                "worker_update_secret": self.worker_update_secret,
                "kv_key": self.kv_key,
                "kv_namespace_id": self.kv_namespace_id,
                "kv_sync_status": self.kv_sync_status,
                "kv_sync_error": self.kv_sync_error,
                "kv_last_synced_url": self.kv_last_synced_url,
                "account_id": self.account_id,
                "custom_public_url": self.custom_public_url,
                "has_saved_token": bool(self.tunnel_token),
                "has_kv_api_token": bool(self.kv_api_token),
                "last_error": self.last_error,
                "recent_logs": list(self._logs)[-15:],
            }
