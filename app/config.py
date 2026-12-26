from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent.parent

DEFAULT_CONFIG_PATH = BASE_DIR / "config.yaml"
CERTS_DIR = BASE_DIR / "certs"


class ResponseMappingConfig(BaseModel):
    list_path: str = "data.list"
    next_cursor_path: str = "data.next_cursor"
    total_page_path: str = "data.total_page"
    id_field: str = "id"
    uid_field: str = "uid"
    name_field: str = "item_name"
    item_type_field: str = "item_type"
    rarity_field: str = "rarity"
    is_up_field: str = "is_up"
    time_field: str = "gacha_time"
    pool_field: str = "pool_type"


class TargetApiConfig(BaseModel):
    url_pattern: str = ""
    method: str = "GET"
    pool_param: str = "pool_type"
    page_param: str = "page"
    size_param: str = "page_size"
    cursor_param: str = "end_id"
    page_size: int = 20
    request_interval_ms: int = 400
    max_pages_per_pool: int = 200
    pool_mapping: dict[str, str] = Field(
        default_factory=lambda: {
            "1": "limited_char",
            "2": "limited_weapon",
            "3": "standard_char",
            "4": "standard_weapon",
            "5": "beginner",
        }
    )
    response_mapping: ResponseMappingConfig = Field(default_factory=ResponseMappingConfig)


class ProxyConfig(BaseModel):
    mode: str = "regular"  # "regular" (TUN-safe + auto system proxy) | "local" (WinDivert process mode)
    auto_system_proxy: bool = True
    auto_stop_on_capture: bool = False
    process_name: str = "SilverPalaceClient-Win64-Shipping.exe,EpicWebHelper.exe,SilverPalaceClient.exe"
    fallback_host: str = "127.0.0.1"
    fallback_port: int = 8899
    sniffer_mode: bool = False
    allowed_hosts: list[str] = Field(
        default_factory=lambda: [
            "happyelement.com.cn",
            "happyelements.com",
            "leyuansu.com",
            "elementagames.com",
        ]
    )
    samples_path: str = "logs/captured_samples.json"
    max_samples: int = 100
    url_keywords: list[str] = Field(
        default_factory=lambda: [
            "gacha",
            "record",
            "history",
            "curtain",
            "draw",
            "pull",
            "summon",
            "banner",
        ]
    )
    url_regexes: list[str] = Field(default_factory=list)
    target_api: TargetApiConfig = Field(default_factory=TargetApiConfig)


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765
    db_path: str = "data/spcardlog.db"


class GameConfig(BaseModel):
    standard_5star_items: list[str] = Field(default_factory=list)
    limited_5star_items: list[str] = Field(default_factory=list)


class AppConfig(BaseModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    proxy: ProxyConfig = Field(default_factory=ProxyConfig)
    game: GameConfig = Field(default_factory=GameConfig)

    def resolve_path(self, relative_or_abs: str) -> Path:
        p = Path(relative_or_abs)
        if p.is_absolute():
            return p
        return (BASE_DIR / p).resolve()


def load_config(path: Path | None = None) -> AppConfig:
    cfg_path = path or DEFAULT_CONFIG_PATH
    if not cfg_path.exists():
        return AppConfig()
    with cfg_path.open("r", encoding="utf-8") as f:
        raw: dict[str, Any] = yaml.safe_load(f) or {}
    return AppConfig.model_validate(raw)


def save_config(config: AppConfig, path: Path | None = None) -> None:
    cfg_path = path or DEFAULT_CONFIG_PATH
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    with cfg_path.open("w", encoding="utf-8") as f:
        yaml.safe_dump(
            config.model_dump(mode="json"),
            f,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
        )
