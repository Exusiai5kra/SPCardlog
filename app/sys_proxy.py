from __future__ import annotations

import atexit
import ctypes
import json
import logging
import platform
from pathlib import Path
from typing import Any

from app.config import BASE_DIR

logger = logging.getLogger("spcardlog.sys_proxy")

INTERNET_SETTINGS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
INTERNET_OPTION_SETTINGS_CHANGED = 39
INTERNET_OPTION_REFRESH = 37
BACKUP_FILE = BASE_DIR / "data" / "sys_proxy_backup.json"


def _notify_wininet() -> None:
    try:
        wininet = ctypes.windll.Wininet
        wininet.InternetSetOptionW(0, INTERNET_OPTION_SETTINGS_CHANGED, 0, 0)
        wininet.InternetSetOptionW(0, INTERNET_OPTION_REFRESH, 0, 0)
    except Exception as exc:
        logger.warning("Failed to notify WinINet proxy refresh: %s", exc)


def _apply_registry_backup(backup: dict[str, Any]) -> None:
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        INTERNET_SETTINGS_KEY,
        0,
        winreg.KEY_WRITE,
    ) as key:
        for name in ("ProxyEnable", "ProxyServer", "ProxyOverride"):
            entry = backup.get(name)
            if entry is None:
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
            else:
                val, reg_type = entry
                winreg.SetValueEx(key, name, 0, int(reg_type), val)
    _notify_wininet()


def recover_stale_system_proxy(expected_proxy_prefix: str = "127.0.0.1:") -> bool:
    """Crash recovery: if a previous run was force-killed while proxy was active, restore original settings."""
    if platform.system() != "Windows" or not BACKUP_FILE.exists():
        return False

    import winreg

    try:
        backup = json.loads(BACKUP_FILE.read_text(encoding="utf-8"))
        # Only restore if current Windows ProxyServer still points to our local loopback proxy
        current_server = ""
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            INTERNET_SETTINGS_KEY,
            0,
            winreg.KEY_READ,
        ) as key:
            try:
                current_server = str(winreg.QueryValueEx(key, "ProxyServer")[0])
            except FileNotFoundError:
                current_server = ""

        if current_server.startswith(expected_proxy_prefix):
            _apply_registry_backup(backup)
            logger.warning("Recovered stale Windows system proxy from previous unexpected exit.")
            restored = True
        else:
            restored = False
        BACKUP_FILE.unlink(missing_ok=True)
        return restored
    except Exception as exc:
        logger.warning("Failed to recover stale system proxy backup: %s", exc)
        return False


class WindowsSystemProxyManager:
    """Safely toggles Windows User HTTP Proxy with disk-backed crash recovery."""

    def __init__(self) -> None:
        self._backup: dict[str, Any] | None = None
        self._enabled_by_us = False
        recover_stale_system_proxy()
        atexit.register(self.restore)

    @property
    def is_active(self) -> bool:
        return self._enabled_by_us

    def enable(self, host: str = "127.0.0.1", port: int = 8899) -> bool:
        if platform.system() != "Windows":
            return False
        if self._enabled_by_us:
            return True

        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                INTERNET_SETTINGS_KEY,
                0,
                winreg.KEY_READ | winreg.KEY_WRITE,
            ) as key:
                backup: dict[str, Any] = {}
                for name in ("ProxyEnable", "ProxyServer", "ProxyOverride"):
                    try:
                        val, reg_type = winreg.QueryValueEx(key, name)
                        backup[name] = [val, reg_type]
                    except FileNotFoundError:
                        backup[name] = None
                self._backup = backup

                # Persist backup to disk BEFORE modifying registry (crash-safe)
                BACKUP_FILE.parent.mkdir(parents=True, exist_ok=True)
                BACKUP_FILE.write_text(
                    json.dumps(backup, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

                proxy_addr = f"{host}:{port}"
                winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1)
                winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, proxy_addr)
                winreg.SetValueEx(
                    key,
                    "ProxyOverride",
                    0,
                    winreg.REG_SZ,
                    "localhost;127.*;10.*;172.16.*;192.168.*;<local>",
                )

            _notify_wininet()
            self._enabled_by_us = True
            logger.info("Windows system proxy enabled -> %s:%s (crash-safe backup persisted)", host, port)
            return True
        except Exception as exc:
            logger.exception("Failed to enable Windows system proxy: %s", exc)
            return False

    def restore(self) -> bool:
        if platform.system() != "Windows" or not self._enabled_by_us:
            return False

        try:
            _apply_registry_backup(self._backup or {})
            self._enabled_by_us = False
            self._backup = None
            BACKUP_FILE.unlink(missing_ok=True)
            logger.info("Windows system proxy restored to original settings.")
            return True
        except Exception as exc:
            logger.exception("Failed to restore Windows system proxy: %s", exc)
            return False
