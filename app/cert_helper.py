from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path
from typing import Any

from app.config import CERTS_DIR


def get_mitmproxy_cert_path() -> Path:
    """Store mitmproxy CA certs inside the portable app directory (<AppDir>/certs/)."""
    return CERTS_DIR / "mitmproxy-ca-cert.cer"


def get_install_command() -> str:
    cert_path = get_mitmproxy_cert_path()
    return f'certutil -user -addstore Root "{cert_path}"'


def ensure_mitmproxy_cert_exists() -> Path:
    """Ensure ~/.mitmproxy/mitmproxy-ca-cert.cer is generated without starting the proxy."""
    cert_path = get_mitmproxy_cert_path()
    if cert_path.exists():
        return cert_path
    cert_dir = cert_path.parent
    cert_dir.mkdir(parents=True, exist_ok=True)
    try:
        from mitmproxy.certs import CertStore

        CertStore.from_store(cert_dir, "mitmproxy", 2048)
    except Exception:
        pass
    return cert_path


def install_windows_cert() -> dict[str, Any]:
    """Generate mitmproxy CA cert if missing and trigger Windows native 1-click trust dialog."""
    if platform.system() != "Windows":
        return {"ok": False, "detail": "仅支持 Windows 自动安装。"}
    cert_path = ensure_mitmproxy_cert_exists()
    if not cert_path.exists():
        return {"ok": False, "detail": f"未能生成证书文件：{cert_path}"}
    try:
        proc = subprocess.run(
            ["certutil", "-user", "-addstore", "Root", str(cert_path)],
            capture_output=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw_bytes = (proc.stdout or b"") + (proc.stderr or b"")
        out = raw_bytes.decode("mbcs", errors="replace").strip()
        status = check_windows_cert_status()
        return {
            "ok": status["installed"],
            "returncode": proc.returncode,
            "output": out,
            "cert": status,
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": "等待 Windows 证书确认弹窗超时，请重试并在弹窗中点击「是」。"}
    except Exception as exc:
        return {"ok": False, "detail": f"安装证书失败：{exc}"}


def uninstall_windows_cert() -> dict[str, Any]:
    """Remove mitmproxy CA cert from Windows CurrentUser Root store."""
    if platform.system() != "Windows":
        return {"ok": False, "detail": "仅支持 Windows 自动卸载。"}
    try:
        proc = subprocess.run(
            ["certutil", "-user", "-delstore", "Root", "mitmproxy"],
            capture_output=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw_bytes = (proc.stdout or b"") + (proc.stderr or b"")
        out = raw_bytes.decode("mbcs", errors="replace").strip()
        status = check_windows_cert_status()
        return {
            "ok": not status["installed"],
            "returncode": proc.returncode,
            "output": out,
            "cert": status,
        }
    except Exception as exc:
        return {"ok": False, "detail": f"卸载证书失败：{exc}"}


def check_windows_cert_status() -> dict[str, Any]:
    """Check whether mitmproxy CA cert exists and is installed in Windows CurrentUser Root store."""
    cert_path = get_mitmproxy_cert_path()
    cert_exists = cert_path.exists()
    installed = False
    detail = ""

    if platform.system() != "Windows":
        return {
            "os": platform.system(),
            "cert_path": str(cert_path),
            "cert_exists": cert_exists,
            "installed": False,
            "install_command": get_install_command(),
            "detail": "非 Windows 系统，请手动导入 mitmproxy 根证书。",
        }

    try:
        # Query CurrentUser Root store for mitmproxy (capture raw bytes for GBK/UTF-8 safety on Windows)
        proc = subprocess.run(
            ["certutil", "-user", "-store", "Root", "mitmproxy"],
            capture_output=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw_bytes = (proc.stdout or b"") + (proc.stderr or b"")
        output = raw_bytes.decode("mbcs", errors="replace")
        if proc.returncode == 0 and "mitmproxy" in output.lower():
            installed = True
            detail = "mitmproxy 根证书已安装至当前用户受信任的根证书颁发机构。"
        else:
            installed = False
            if not cert_exists:
                detail = "尚未生成 mitmproxy 证书。请先启动一次抓包代理生成证书，再执行安装命令。"
            else:
                detail = "检测到证书文件但尚未导入 Windows 受信任根证书颁发机构，请运行下方命令安装。"
    except Exception as exc:
        detail = f"证书检测未能完成（{exc}），可手动运行安装命令确认。"

    return {
        "os": "Windows",
        "cert_path": str(cert_path),
        "cert_exists": cert_exists,
        "installed": installed,
        "install_command": get_install_command(),
        "detail": detail,
        "user_profile": os.environ.get("USERPROFILE", str(Path.home())),
    }
