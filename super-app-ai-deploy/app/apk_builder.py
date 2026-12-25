import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path
from typing import Any, Optional

from PIL import Image, ImageDraw, ImageFont


def _sanitize_java_pkg_segment(slug: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_]", "_", slug.lower())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"app_{cleaned}"
    return cleaned


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "\\'")
    )


def _java_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    c = (hex_color or "#6366f1").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    except Exception:
        return (99, 102, 241)


class AndroidApkBuilder:
    """Builds a real, signed, installable Android WebView APK directly using local Android SDK + JDK.

    Requires ZERO Node.js and ZERO Gradle internet downloads.
    """

    def __init__(self, project_dir: Path):
        self.project_dir = project_dir
        self.keystore_path = project_dir / "data" / "keystore" / "superapp-debug.jks"

    def detect_toolchain(self) -> dict[str, Any]:
        jdk_candidates = [
            Path(os.environ.get("JAVA_HOME", "")) if os.environ.get("JAVA_HOME") else None,
            Path(r"C:\Program Files\Android\Android Studio\jbr"),
            Path(r"C:\Program Files\Eclipse Adoptium"),
        ]
        jdk_dir: Optional[Path] = None
        for cand in jdk_candidates:
            if cand and (cand / "bin" / "javac.exe").is_file():
                jdk_dir = cand
                break
            if cand and (cand / "bin" / "javac").is_file():
                jdk_dir = cand
                break
        if not jdk_dir:
            javac_in_path = shutil.which("javac")
            if javac_in_path:
                jdk_dir = Path(javac_in_path).resolve().parent.parent

        sdk_candidates = [
            Path(os.environ.get("ANDROID_HOME", "")) if os.environ.get("ANDROID_HOME") else None,
            Path(os.environ.get("ANDROID_SDK_ROOT", "")) if os.environ.get("ANDROID_SDK_ROOT") else None,
            Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk"
            if os.environ.get("LOCALAPPDATA")
            else None,
            Path.home() / "Android" / "Sdk",
        ]
        sdk_dir: Optional[Path] = None
        for cand in sdk_candidates:
            if cand and (cand / "platforms").is_dir() and (cand / "build-tools").is_dir():
                sdk_dir = cand
                break

        build_tools_dir: Optional[Path] = None
        android_jar: Optional[Path] = None
        platform_api: int = 34

        if sdk_dir:
            bt_dirs = sorted(
                [p for p in (sdk_dir / "build-tools").iterdir() if p.is_dir()],
                key=lambda p: p.name,
                reverse=True,
            )
            # Prefer stable 34.x / 35.x / 36.x with aapt2 & d8
            for d in bt_dirs:
                if (d / "aapt2.exe").is_file() or (d / "aapt2").is_file():
                    build_tools_dir = d
                    break

            plat_dirs = sorted(
                [p for p in (sdk_dir / "platforms").iterdir() if p.is_dir() and (p / "android.jar").is_file()],
                key=lambda p: p.name,
            )
            # Prefer android-34 (stable integer API level) if present, else highest integer API
            preferred = sdk_dir / "platforms" / "android-34" / "android.jar"
            if preferred.is_file():
                android_jar = preferred
                platform_api = 34
            elif plat_dirs:
                chosen = plat_dirs[-1]
                android_jar = chosen / "android.jar"
                m = re.search(r"(\d+)", chosen.name)
                if m:
                    platform_api = int(m.group(1))

        ready = bool(jdk_dir and sdk_dir and build_tools_dir and android_jar)
        return {
            "ready": ready,
            "jdk_dir": str(jdk_dir) if jdk_dir else "",
            "sdk_dir": str(sdk_dir) if sdk_dir else "",
            "build_tools_dir": str(build_tools_dir) if build_tools_dir else "",
            "android_jar": str(android_jar) if android_jar else "",
            "platform_api": platform_api,
            "reason": "" if ready else "Cần cài Android SDK + JDK (hoặc Android Studio) để build .apk ngay trên máy.",
        }

    def _run_tool(self, cmd: list[str], env: dict[str, str], cwd: Path, logs: list[str], step_name: str) -> None:
        logs.append(f"[{step_name}] {' '.join(cmd[:4])} ...")
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
            logs.append(f"[{step_name} ERROR] {err[:800]}")
            raise RuntimeError(f"Lỗi bước {step_name}: {err[:500]}")
        logs.append(f"[{step_name}] OK")

    def _ensure_keystore(self, jdk_dir: Path, env: dict[str, str], logs: list[str]) -> Path:
        self.keystore_path.parent.mkdir(parents=True, exist_ok=True)
        if self.keystore_path.is_file():
            return self.keystore_path
        keytool = jdk_dir / "bin" / ("keytool.exe" if os.name == "nt" else "keytool")
        cmd = [
            str(keytool),
            "-genkeypair",
            "-v",
            "-keystore",
            str(self.keystore_path),
            "-storepass",
            "superapp123",
            "-alias",
            "superapp",
            "-keypass",
            "superapp123",
            "-keyalg",
            "RSA",
            "-keysize",
            "2048",
            "-validity",
            "10000",
            "-dname",
            "CN=SuperAppAI, OU=Mobile, O=SuperAppAI, L=VN, ST=VN, C=VN",
        ]
        self._run_tool(cmd, env, self.keystore_path.parent, logs, "KEYSTORE")
        return self.keystore_path

    def _generate_launcher_icon(self, out_png: Path, app_name: str, color_hex: str) -> None:
        out_png.parent.mkdir(parents=True, exist_ok=True)
        size = 192
        r, g, b = _hex_to_rgb(color_hex)
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle([(8, 8), (size - 8, size - 8)], radius=40, fill=(r, g, b, 255))

        # Subtle top sheen
        lighter = (min(255, r + 40), min(255, g + 40), min(255, b + 40), 90)
        draw.rounded_rectangle([(16, 16), (size - 16, size // 2)], radius=32, fill=lighter)

        letter = (app_name.strip()[:1] or "A").upper()
        try:
            font = ImageFont.truetype("arialbd.ttf", 88)
        except Exception:
            try:
                font = ImageFont.truetype("DejaVuSans-Bold.ttf", 88)
            except Exception:
                font = ImageFont.load_default()
        bbox = draw.textbbox((0, 0), letter, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(((size - tw) / 2, (size - th) / 2 - bbox[1]), letter, fill=(255, 255, 255, 255), font=font)
        img.save(str(out_png), format="PNG")

    def build_apk(
        self,
        *,
        app_dir: Path,
        slug: str,
        app_name: str,
        color_hex: str,
        target_url: str,
        version_name: str = "1.0.0",
    ) -> dict[str, Any]:
        tc = self.detect_toolchain()
        if not tc["ready"]:
            return {"ok": False, "error": tc["reason"], "logs": [], "toolchain": tc}

        logs: list[str] = []
        jdk_dir = Path(tc["jdk_dir"])
        bt_dir = Path(tc["build_tools_dir"])
        android_jar = Path(tc["android_jar"])
        target_sdk = min(int(tc["platform_api"]), 34)

        pkg_seg = _sanitize_java_pkg_segment(slug)
        package_id = f"com.superapp.{pkg_seg}"
        pkg_rel_path = Path(*package_id.split("."))

        mobile_dir = app_dir / "05_mobile"
        build_dir = mobile_dir / "build"
        output_dir = mobile_dir / "output"
        if build_dir.exists():
            shutil.rmtree(build_dir, ignore_errors=True)
        res_dir = build_dir / "res"
        gen_dir = build_dir / "gen"
        src_dir = build_dir / "src" / pkg_rel_path
        obj_dir = build_dir / "obj"
        dex_dir = build_dir / "dex"
        for d in (res_dir / "drawable", res_dir / "values", gen_dir, src_dir, obj_dir, dex_dir, output_dir):
            d.mkdir(parents=True, exist_ok=True)

        # Save mobile_config.json
        mobile_cfg = {
            "slug": slug,
            "app_name": app_name,
            "package_id": package_id,
            "version_name": version_name,
            "target_url": target_url,
            "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        (mobile_dir / "mobile_config.json").write_text(
            json.dumps(mobile_cfg, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # 1. Resources + Icon
        self._generate_launcher_icon(res_dir / "drawable" / "ic_launcher.png", app_name, color_hex)
        (res_dir / "values" / "strings.xml").write_text(
            f'<?xml version="1.0" encoding="utf-8"?>\n'
            f"<resources>\n"
            f'    <string name="app_name">{_xml_escape(app_name)}</string>\n'
            f"</resources>\n",
            encoding="utf-8",
        )

        manifest_xml = f"""<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="{package_id}"
    android:versionCode="1"
    android:versionName="{_xml_escape(version_name)}">

    <uses-sdk android:minSdkVersion="24" android:targetSdkVersion="{target_sdk}" />
    <uses-permission android:name="android.permission.INTERNET" />
    <uses-permission android:name="android.permission.ACCESS_NETWORK_STATE" />

    <application
        android:label="@string/app_name"
        android:icon="@drawable/ic_launcher"
        android:usesCleartextTraffic="true"
        android:hardwareAccelerated="true"
        android:theme="@android:style/Theme.DeviceDefault.NoActionBar">
        <activity
            android:name=".MainActivity"
            android:exported="true"
            android:configChanges="orientation|screenSize|keyboardHidden">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
"""
        manifest_path = build_dir / "AndroidManifest.xml"
        manifest_path.write_text(manifest_xml, encoding="utf-8")

        # 2. MainActivity.java (Clean native WebView + editable server URL fallback)
        main_activity_java = f"""package {package_id};

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.os.Bundle;
import android.view.KeyEvent;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.LinearLayout;

public class MainActivity extends Activity {{
    private static final String DEFAULT_URL = "{_java_escape(target_url)}";
    private static final String PREFS_NAME = "superapp_prefs";
    private static final String KEY_URL = "server_url";

    private WebView webView;
    private SharedPreferences prefs;

    @Override
    protected void onCreate(Bundle savedInstanceState) {{
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE);

        webView = new WebView(this);
        webView.setBackgroundColor(Color.parseColor("#0b1020"));
        setContentView(webView);

        WebSettings ws = webView.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setDatabaseEnabled(true);
        ws.setAllowFileAccess(true);
        ws.setLoadWithOverviewMode(true);
        ws.setUseWideViewPort(true);
        ws.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);

        webView.addJavascriptInterface(new MobileBridge(), "SuperAppMobile");
        webView.setWebChromeClient(new WebChromeClient());
        webView.setWebViewClient(new WebViewClient() {{
            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {{
                if (request != null && request.isForMainFrame()) {{
                    showOfflinePage(getCurrentUrl(), String.valueOf(error.getDescription()));
                }}
            }}

            @Override
            @SuppressWarnings("deprecation")
            public void onReceivedError(WebView view, int errorCode, String description, String failingUrl) {{
                showOfflinePage(failingUrl, description);
            }}
        }});

        webView.loadUrl(getCurrentUrl());
    }}

    private String getCurrentUrl() {{
        return prefs.getString(KEY_URL, DEFAULT_URL);
    }}

    private void showOfflinePage(String url, String reason) {{
        String html = "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            + "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            + "<style>body{{margin:0;padding:24px;min-height:100vh;display:flex;align-items:center;justify-content:center;"
            + "background:#0b1020;color:#e2e8f0;font-family:system-ui,sans-serif;text-align:center;}}"
            + ".card{{max-width:360px;background:#131b31;border:1px solid #263354;border-radius:16px;padding:24px;}}"
            + "h2{{margin:0 0 8px;font-size:20px;}}p{{color:#94a3b8;font-size:14px;word-break:break-all;}}"
            + "button{{margin:8px 4px;padding:10px 16px;border-radius:10px;border:none;font-weight:600;font-size:14px;}}"
            + ".primary{{background:#6366f1;color:#fff;}}.ghost{{background:#1e293b;color:#e2e8f0;}}</style></head>"
            + "<body><div class='card'><h2>Không kết nối được máy chủ</h2>"
            + "<p>" + url + "</p><p>Lỗi: " + reason + "</p>"
            + "<button class='primary' onclick='SuperAppMobile.reload()'>Thử lại</button>"
            + "<button class='ghost' onclick='SuperAppMobile.openServerConfig()'>Đổi URL</button>"
            + "</div></body></html>";
        webView.loadDataWithBaseURL(null, html, "text/html", "utf-8", null);
    }}

    private void openUrlDialog() {{
        runOnUiThread(new Runnable() {{
            @Override
            public void run() {{
                final EditText input = new EditText(MainActivity.this);
                input.setText(getCurrentUrl());
                input.setSingleLine(true);

                LinearLayout box = new LinearLayout(MainActivity.this);
                box.setOrientation(LinearLayout.VERTICAL);
                box.setPadding(48, 24, 48, 8);
                box.addView(input);

                new AlertDialog.Builder(MainActivity.this)
                    .setTitle("Địa chỉ máy chủ Super App")
                    .setView(box)
                    .setPositiveButton("Lưu & Tải lại", new DialogInterface.OnClickListener() {{
                        @Override
                        public void onClick(DialogInterface dialog, int which) {{
                            String nextUrl = input.getText().toString().trim();
                            if (!nextUrl.isEmpty()) {{
                                prefs.edit().putString(KEY_URL, nextUrl).apply();
                                webView.loadUrl(nextUrl);
                            }}
                        }}
                    }})
                    .setNeutralButton("Mặc định", new DialogInterface.OnClickListener() {{
                        @Override
                        public void onClick(DialogInterface dialog, int which) {{
                            prefs.edit().remove(KEY_URL).apply();
                            webView.loadUrl(DEFAULT_URL);
                        }}
                    }})
                    .setNegativeButton("Đóng", null)
                    .show();
            }}
        }});
    }}

    private class MobileBridge {{
        @JavascriptInterface
        public void reload() {{
            runOnUiThread(new Runnable() {{
                @Override
                public void run() {{
                    webView.loadUrl(getCurrentUrl());
                }}
            }});
        }}

        @JavascriptInterface
        public void openServerConfig() {{
            openUrlDialog();
        }}
    }}

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {{
        if (keyCode == KeyEvent.KEYCODE_BACK && webView.canGoBack()) {{
            webView.goBack();
            return true;
        }}
        return super.onKeyDown(keyCode, event);
    }}
}}
"""
        (src_dir / "MainActivity.java").write_text(main_activity_java, encoding="utf-8")

        env = os.environ.copy()
        env["JAVA_HOME"] = str(jdk_dir)
        env["PATH"] = f"{jdk_dir / 'bin'}{os.pathsep}{bt_dir}{os.pathsep}{env.get('PATH', '')}"

        is_win = os.name == "nt"
        aapt2 = bt_dir / ("aapt2.exe" if is_win else "aapt2")
        d8 = bt_dir / ("d8.bat" if is_win else "d8")
        zipalign = bt_dir / ("zipalign.exe" if is_win else "zipalign")
        apksigner = bt_dir / ("apksigner.bat" if is_win else "apksigner")
        javac = jdk_dir / "bin" / ("javac.exe" if is_win else "javac")

        compiled_res = build_dir / "compiled_res.zip"
        unaligned_apk = build_dir / "unaligned.apk"
        aligned_apk = build_dir / "aligned.apk"
        final_apk = output_dir / f"{slug}.apk"

        try:
            self._run_tool(
                [str(aapt2), "compile", "--dir", str(res_dir), "-o", str(compiled_res)],
                env,
                build_dir,
                logs,
                "AAPT2_COMPILE",
            )
            self._run_tool(
                [
                    str(aapt2),
                    "link",
                    "-o",
                    str(unaligned_apk),
                    "-I",
                    str(android_jar),
                    "--manifest",
                    str(manifest_path),
                    "--java",
                    str(gen_dir),
                    str(compiled_res),
                ],
                env,
                build_dir,
                logs,
                "AAPT2_LINK",
            )

            java_files = [str(p) for p in src_dir.rglob("*.java")] + [str(p) for p in gen_dir.rglob("*.java")]
            self._run_tool(
                [
                    str(javac),
                    "--release",
                    "8",
                    "-classpath",
                    str(android_jar),
                    "-d",
                    str(obj_dir),
                    *java_files,
                ],
                env,
                build_dir,
                logs,
                "JAVAC",
            )

            class_files = [str(p) for p in obj_dir.rglob("*.class")]
            self._run_tool(
                [str(d8), "--lib", str(android_jar), "--output", str(dex_dir), *class_files],
                env,
                build_dir,
                logs,
                "D8_DEX",
            )

            dex_file = dex_dir / "classes.dex"
            if not dex_file.is_file():
                raise RuntimeError("d8 không tạo được classes.dex")

            with zipfile.ZipFile(str(unaligned_apk), "a", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.write(str(dex_file), arcname="classes.dex")
            logs.append("[PACK_DEX] OK")

            self._run_tool(
                [str(zipalign), "-f", "-p", "4", str(unaligned_apk), str(aligned_apk)],
                env,
                build_dir,
                logs,
                "ZIPALIGN",
            )

            ks = self._ensure_keystore(jdk_dir, env, logs)
            self._run_tool(
                [
                    str(apksigner),
                    "sign",
                    "--ks",
                    str(ks),
                    "--ks-pass",
                    "pass:superapp123",
                    "--ks-key-alias",
                    "superapp",
                    "--key-pass",
                    "pass:superapp123",
                    "--out",
                    str(final_apk),
                    str(aligned_apk),
                ],
                env,
                build_dir,
                logs,
                "APKSIGNER",
            )

            size_bytes = final_apk.stat().st_size
            return {
                "ok": True,
                "apk_path": str(final_apk),
                "size_bytes": size_bytes,
                "package_id": package_id,
                "target_url": target_url,
                "built_at": mobile_cfg["built_at"],
                "logs": logs,
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc), "logs": logs, "toolchain": tc}
