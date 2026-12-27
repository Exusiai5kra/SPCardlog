from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse


def find_game_install_dir() -> Path | None:
    """Auto-detect Silver Palace install path from launcher config (Starward-style)."""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    for folder in ("SilverPalaceLauncherCN", "SilverPalaceLauncherGlobal"):
        try:
            binding_file = Path(appdata) / folder / "game_install_binding.conf.dat"
            if not binding_file.exists():
                continue
            text = binding_file.read_text(encoding="utf-8", errors="ignore")
            first_line = text.strip().splitlines()[0]
            data = json.loads(first_line)
            if isinstance(data, list) and data:
                raw_path = data[0].get("SilverPalacerPath") or data[0].get("SilverPalacePath")
                if raw_path:
                    p = Path(raw_path)
                    if p.exists():
                        return p
        except Exception:
            continue
    return None


def detect_latest_role_info() -> dict[str, Any]:
    """Read cef3.log / webcache to auto-detect the player's real role_id and recent pool_ids."""
    game_dir = find_game_install_dir()
    if not game_dir:
        return {"game_dir": None, "role_id": None, "world_id": None, "region": None}

    saved_dir = game_dir / "SilverPalace" / "Saved"
    cef_log = saved_dir / "Logs" / "cef3.log"
    role_id: str | None = None
    world_id: str | None = None
    region: str | None = None

    if cef_log.exists():
        try:
            content = cef_log.read_text(encoding="utf-8", errors="ignore")
            matches = re.findall(
                r"https?://[^\s\"']+/gacha/redirect\?[^\s\"']+",
                content,
            )
            if matches:
                qs = parse_qs(urlparse(matches[-1]).query)
                role_id = qs.get("role_id", [None])[0]
                world_id = qs.get("world_id", [None])[0]
                region = qs.get("region", [None])[0]
        except Exception:
            pass

    return {
        "game_dir": str(game_dir),
        "role_id": role_id,
        "world_id": world_id,
        "region": region,
    }
