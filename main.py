from __future__ import annotations

import argparse
import atexit
import ctypes
import logging
from logging.handlers import RotatingFileHandler
import os
import sys
import webbrowser
from threading import Timer

import uvicorn

from app.cert_helper import check_windows_cert_status, uninstall_windows_cert
from app.config import BASE_DIR, load_config
from app.database import GachaRepository
from app.mock_data import DEMO_UID, generate_mock_records
from app.sys_proxy import recover_stale_system_proxy

_log_dir = BASE_DIR / "logs"
_log_dir.mkdir(parents=True, exist_ok=True)
_log_file = _log_dir / "spcardlog.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        RotatingFileHandler(
            str(_log_file),
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        ),
    ],
)
logger = logging.getLogger("spcardlog")


def _cleanup_on_exit() -> None:
    """Silently restore Windows system proxy and uninstall mitmproxy root cert on exit."""
    try:
        recover_stale_system_proxy()
    except Exception:
        pass
    try:
        uninstall_windows_cert()
    except Exception:
        pass


def _install_windows_close_handler() -> None:
    """Ensure clicking the CMD window X button also triggers silent proxy restore & cert removal."""
    if sys.platform != "win32":
        return
    try:
        HANDLER_ROUTINE = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_ulong)

        def _ctrl_handler(_ctrl_type: int) -> bool:
            _cleanup_on_exit()
            return False

        # Keep reference alive on module
        global _win_ctrl_handler_ref
        _win_ctrl_handler_ref = HANDLER_ROUTINE(_ctrl_handler)
        ctypes.windll.kernel32.SetConsoleCtrlHandler(_win_ctrl_handler_ref, True)
    except Exception:
        pass


def _disable_console_close_button() -> None:
    """Grey out the console window X button and disable QuickEdit freeze so users exit via Ctrl+C."""
    if sys.platform != "win32":
        return
    try:
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            hmenu = ctypes.windll.user32.GetSystemMenu(hwnd, False)
            if hmenu:
                SC_CLOSE = 0xF060
                MF_BYCOMMAND = 0x00000000
                ctypes.windll.user32.DeleteMenu(hmenu, SC_CLOSE, MF_BYCOMMAND)
        # Disable QuickEdit mode so clicking inside the console never pauses the server
        STD_INPUT_HANDLE = -10
        ENABLE_QUICK_EDIT_MODE = 0x0040
        ENABLE_EXTENDED_FLAGS = 0x0080
        h_in = ctypes.windll.kernel32.GetStdHandle(STD_INPUT_HANDLE)
        mode = ctypes.c_uint32(0)
        if ctypes.windll.kernel32.GetConsoleMode(h_in, ctypes.byref(mode)):
            new_mode = (mode.value & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS
            ctypes.windll.kernel32.SetConsoleMode(h_in, new_mode)
    except Exception:
        pass


def cmd_serve(host: str | None, port: int | None, open_browser: bool) -> None:
    atexit.register(_cleanup_on_exit)
    _install_windows_close_handler()
    _disable_console_close_button()
    cfg = load_config()
    bind_host = host or cfg.server.host
    bind_port = port or cfg.server.port

    cert = check_windows_cert_status()
    print("=" * 68)
    print("  《白银之城》(Silver Palace) 破幕记录拦截与可视化统计工具")
    print("=" * 68)
    print(f"  Web 控制台地址 : http://{bind_host}:{bind_port}")
    print(f"  默认拦截模式   : {cfg.proxy.mode} (进程: {cfg.proxy.process_name})")
    print(f"  回退代理端口   : {cfg.proxy.fallback_host}:{cfg.proxy.fallback_port}")
    if cert["installed"]:
        print("  HTTPS 根证书   : [已安装] 受信任根证书颁发机构检测通过")
    else:
        print("  HTTPS 根证书   : [未安装] 若需抓包，请执行以下命令安装证书：")
        print(f"    {cert['install_command']}")
    print("  安全退出方式   : 在本窗口按 Ctrl + C（退出时自动还原系统代理并卸载临时证书）")
    print("=" * 68)

    if open_browser:
        url = f"http://{bind_host}:{bind_port}"

        def _open() -> None:
            try:
                if sys.platform == "win32":
                    os.startfile(url)  # type: ignore[attr-defined]
                else:
                    webbrowser.open(url)
            except Exception:
                webbrowser.open(url)

        Timer(1.2, _open).start()

    from app.api import app as fastapi_app

    try:
        uvicorn.run(
            fastapi_app,
            host=bind_host,
            port=bind_port,
            reload=False,
            use_colors=False,
        )
    except KeyboardInterrupt:
        pass
    except SystemExit:
        pass
    except Exception as exc:
        logger.exception("服务运行异常退出：%s", exc)
    finally:
        print("\n" + "=" * 68)
        print("  [退出流程] 正在还原 Windows 系统代理并静默卸载临时证书...")
        _cleanup_on_exit()
        print("  [退出流程] 清理完成！系统代理与证书已恢复干净状态。")
        print("=" * 68)
        if getattr(sys, "frozen", False) and sys.stdin and sys.stdin.isatty():
            try:
                input("\n请按【回车键 (Enter)】关闭本窗口...")
            except (EOFError, KeyboardInterrupt):
                pass


def cmd_mock(uid: str) -> None:
    cfg = load_config()
    repo = GachaRepository(cfg.resolve_path(cfg.server.db_path))
    records = generate_mock_records(uid=uid)
    inserted, skipped = repo.upsert_records(records)
    print(
        f"[MOCK] 已写入《白银之城》模拟破幕数据至 {cfg.server.db_path} "
        f"(UID={uid}, 总计={len(records)}, 新增={inserted}, 去重跳过={skipped})"
    )


def cmd_cert_check() -> None:
    cert = check_windows_cert_status()
    print(f"证书路径 : {cert['cert_path']}")
    print(f"文件存在 : {cert['cert_exists']}")
    print(f"已信任   : {cert['installed']}")
    print(f"说明     : {cert['detail']}")
    if not cert["installed"]:
        print(f"安装命令 : {cert['install_command']}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="《白银之城》(Silver Palace) 破幕记录拦截与统计工具"
    )
    sub = parser.add_subparsers(dest="command")

    p_serve = sub.add_parser("serve", help="启动 Web 控制台与拦截服务（默认命令）")
    p_serve.add_argument("--host", default=None, help="监听地址")
    p_serve.add_argument("--port", type=int, default=None, help="监听端口")
    p_serve.add_argument("--no-browser", action="store_true", help="启动时不自动打开浏览器")

    p_mock = sub.add_parser("mock", help="生成并导入内置模拟破幕测试数据")
    p_mock.add_argument("--uid", default=DEMO_UID, help="模拟账号 UID")

    sub.add_parser("cert-check", help="检测 Windows mitmproxy 受信任根证书状态")

    args = parser.parse_args()
    if args.command == "mock":
        cmd_mock(args.uid)
    elif args.command == "cert-check":
        cmd_cert_check()
    else:
        host = getattr(args, "host", None)
        port = getattr(args, "port", None)
        no_browser = getattr(args, "no_browser", False)
        cmd_serve(host=host, port=port, open_browser=not no_browser)


if __name__ == "__main__":
    main()
