"""Build portable UAC-admin SPCardlog.exe into dist/SPCardlog/ and zip it."""
from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST_APP_DIR = ROOT / "dist" / "SPCardlog"
ZIP_PATH = ROOT / "dist" / "SPCardlog-Portable-Win64.zip"


def main() -> None:
    pyinstaller = ROOT / ".venv" / "Scripts" / "pyinstaller.exe"
    if not pyinstaller.exists():
        raise SystemExit("PyInstaller not found in .venv/Scripts/pyinstaller.exe")

    if DIST_APP_DIR.exists():
        shutil.rmtree(DIST_APP_DIR)

    cmd = [
        str(pyinstaller),
        "--noconfirm",
        "--clean",
        "--onedir",
        "--console",
        "--uac-admin",
        "--icon",
        str(ROOT / "static" / "assets" / "silverpalace_icon.ico"),
        "--name",
        "SPCardlog",
        "--collect-all",
        "mitmproxy",
        "--collect-all",
        "mitmproxy_rs",
        "--collect-all",
        "mitmproxy_windows",
        "--collect-all",
        "certifi",
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops.auto",
        "--hidden-import",
        "uvicorn.protocols.http.auto",
        "--hidden-import",
        "uvicorn.protocols.websockets.auto",
        "--hidden-import",
        "uvicorn.lifespan.on",
        "--hidden-import",
        "app.api",
        str(ROOT / "main.py"),
    ]

    print("Running PyInstaller...")
    subprocess.run(cmd, cwd=str(ROOT), check=True)

    # Copy portable runtime files right next to SPCardlog.exe (all data stays in this folder)
    shutil.copytree(ROOT / "static", DIST_APP_DIR / "static", dirs_exist_ok=True)
    shutil.copy2(ROOT / "config.yaml", DIST_APP_DIR / "config.yaml")
    shutil.copy2(ROOT / "使用说明.md", DIST_APP_DIR / "使用说明.md")

    # Pre-create clean empty local folders so directory layout is transparent
    for sub in ("data", "logs", "certs"):
        (DIST_APP_DIR / sub).mkdir(exist_ok=True)

    # Update 使用说明.md inside portable dist to mention SPCardlog.exe
    guide = (DIST_APP_DIR / "使用说明.md").read_text(encoding="utf-8")
    guide = guide.replace("直接双击 `start.bat`", "直接双击 `SPCardlog.exe`（默认请求管理员权限）")
    guide = guide.replace(
        "首次运行会自动检测环境（如未安装 Python 3.11+ / `uv`，会自动下载安装并配置依赖），完成后会自动打开浏览器页面",
        "绿色免安装（无需 Python 环境，所有数据/日志/证书均保存在本文件夹内，删除文件夹即彻底卸载），启动后会自动打开浏览器页面",
    )
    (DIST_APP_DIR / "使用说明.md").write_text(guide, encoding="utf-8")

    # Package portable folder into dist/SPCardlog-Portable-Win64.zip
    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(DIST_APP_DIR.rglob("*")):
            if p.is_file():
                rel = Path("SPCardlog") / p.relative_to(DIST_APP_DIR)
                zf.write(p, rel.as_posix())

    size_mb = ZIP_PATH.stat().st_size / (1024 * 1024)
    print(f"SUCCESS: Portable exe built at {DIST_APP_DIR / 'SPCardlog.exe'}")
    print(f"SUCCESS: Portable zip created at {ZIP_PATH} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
