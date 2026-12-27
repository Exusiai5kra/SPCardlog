from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field

PoolType = Literal[
    "limited_char",
    "limited_weapon",
    "standard_char",
    "standard_weapon",
    "beginner",
]


@dataclass(frozen=True)
class PoolMeta:
    key: PoolType
    name: str
    subtitle: str
    hard_pity: int
    item_category: str
    has_limited_up_counter: bool = False
    off_banner_resets_up_pity: bool = True
    selector_target: int | None = None
    # Official comprehensive 5-star & UP expectation rates (for statistical expectation calculation)
    expected_5star_rate: float = 0.015
    expected_up_rate: float = 0.0


POOL_META: dict[PoolType, PoolMeta] = {
    "limited_char": PoolMeta(
        key="limited_char",
        name="限时剧目",
        subtitle="限定角色池 · 歪常驻不重置100抽大保底",
        hard_pity=100,
        item_category="角色",
        has_limited_up_counter=True,
        off_banner_resets_up_pity=False,
        expected_5star_rate=0.018,  # 1.4% 限定UP + 0.4% 常驻五星
        expected_up_rate=0.014,     # 官方公示限定五星含保底综合概率 1.4%
    ),
    "limited_weapon": PoolMeta(
        key="limited_weapon",
        name="限时独白",
        subtitle="限定动机/武器池 · 80抽硬保底",
        hard_pity=80,
        item_category="动机",
        has_limited_up_counter=False,
        off_banner_resets_up_pity=True,
        expected_5star_rate=0.015,  # 官方公示综合概率 1.5%
        expected_up_rate=0.015,
    ),
    "standard_char": PoolMeta(
        key="standard_char",
        name="固定剧目",
        subtitle="常驻角色池 · 80抽硬保底 · 200抽自选",
        hard_pity=80,
        item_category="角色",
        selector_target=200,
        expected_5star_rate=0.015,
        expected_up_rate=0.0,
    ),
    "standard_weapon": PoolMeta(
        key="standard_weapon",
        name="固定独白",
        subtitle="常驻动机池 · 80抽硬保底",
        hard_pity=80,
        item_category="动机",
        expected_5star_rate=0.015,
        expected_up_rate=0.0,
    ),
    "beginner": PoolMeta(
        key="beginner",
        name="新手池",
        subtitle="新手启幕池 · 50抽硬保底",
        hard_pity=50,
        item_category="角色",
        expected_5star_rate=0.020,
        expected_up_rate=0.0,
    ),
}

POOL_ORDER: list[PoolType] = [
    "limited_char",
    "limited_weapon",
    "standard_char",
    "standard_weapon",
    "beginner",
]

POOL_NAME_TO_KEY: dict[str, PoolType] = {
    meta.name: key for key, meta in POOL_META.items()
}


def normalize_item_type(raw_type: str) -> str:
    """Normalize multilingual item_type_name into canonical '角色' or '动机'."""
    cleaned = str(raw_type or "").strip()
    lowered = cleaned.lower()
    if any(k in cleaned for k in ("动机", "動機", "武器", "モチーフ", "동기")) or any(
        k in lowered for k in ("motive", "weapon", "mystery")
    ):
        return "动机"
    if any(k in cleaned for k in ("角色", "キャラクター", "캐릭터", "人物")) or any(
        k in lowered for k in ("character", "char", "partner", "detective")
    ):
        return "角色"
    return cleaned or "角色"


def normalize_pool_type(raw_pool: str) -> PoolType:
    """Normalize multilingual pool name or key into canonical PoolType (CN + Global)."""
    cleaned = str(raw_pool).strip()
    if cleaned in POOL_META:
        return cleaned  # type: ignore[return-value]
    if cleaned in POOL_NAME_TO_KEY:
        return POOL_NAME_TO_KEY[cleaned]

    lowered = cleaned.lower()

    # Simplified / Traditional Chinese & Japanese substring matching
    if any(k in cleaned for k in ("限时剧目", "限時劇目", "限定劇目", "限定演目", "한정 극목")) or (
        any(k in cleaned for k in ("限时", "限時", "限定")) and any(k in cleaned for k in ("角色", "剧目", "劇目"))
    ):
        return "limited_char"
    if any(k in cleaned for k in ("限时独白", "限時獨白", "限定独白", "限定獨白", "한정 독백")) or (
        any(k in cleaned for k in ("限时", "限時", "限定")) and any(k in cleaned for k in ("动机", "動機", "武器", "独白", "獨白"))
    ):
        return "limited_weapon"
    if any(k in cleaned for k in ("固定剧目", "固定劇目", "常驻剧目", "常駐劇目", "恒常劇目", "고정 극목")) or (
        any(k in cleaned for k in ("固定", "常驻", "常駐", "恒常", "常設")) and any(k in cleaned for k in ("角色", "剧目", "劇目"))
    ):
        return "standard_char"
    if any(k in cleaned for k in ("固定独白", "固定獨白", "常驻独白", "常駐獨白", "恒常独白", "고정 독백")) or (
        any(k in cleaned for k in ("固定", "常驻", "常駐", "恒常", "常設")) and any(k in cleaned for k in ("动机", "動機", "武器", "独白", "獨白"))
    ):
        return "standard_weapon"
    if any(k in cleaned for k in ("新手", "启幕", "啟幕", "初心者", "신규")):
        return "beginner"

    # Global English / multilingual keyword matching
    is_limited = any(k in lowered for k in ("limited", "event", "featured", "spotlight"))
    is_standard = any(k in lowered for k in ("permanent", "standard", "fixed", "regular"))
    is_weapon = any(k in lowered for k in ("monologue", "soliloquy", "motive", "weapon"))
    is_char = any(k in lowered for k in ("repertoire", "play", "act", "drama", "character", "char"))
    if is_limited and is_weapon:
        return "limited_weapon"
    if is_limited and is_char:
        return "limited_char"
    if is_standard and is_weapon:
        return "standard_weapon"
    if is_standard and is_char:
        return "standard_char"

    alias_map: dict[str, PoolType] = {
        "1": "limited_char",
        "2": "limited_weapon",
        "3": "standard_char",
        "4": "standard_weapon",
        "5": "beginner",
        "limited_character": "limited_char",
        "character_event": "limited_char",
        "weapon_event": "limited_weapon",
        "standard_character": "standard_char",
        "novice": "beginner",
    }
    if lowered in alias_map:
        return alias_map[lowered]
    raise ValueError(f"Unknown pool_type: {raw_pool!r}")


class GachaRecord(BaseModel):
    uid: str
    record_id: str
    pool_type: PoolType
    item_name: str
    item_type: str = "角色"  # 角色 / 动机
    rarity: int = Field(ge=3, le=5)
    is_up: bool = False
    gacha_time: str  # ISO-like timestamp string e.g. "2026-12-20 14:32:05"
    raw_json: str = "{}"


class FiveStarEvent(BaseModel):
    record_id: str
    item_name: str
    item_type: str
    is_up: bool
    gacha_time: str
    pity_since_last_5star: int
    limited_pity_at_pull: int | None = None
    pull_index: int
    color_tier: Literal["green", "orange", "red"]


class PoolAnalysis(BaseModel):
    pool_type: PoolType
    pool_name: str
    subtitle: str
    hard_pity: int
    total_pulls: int = 0
    five_star_count: int = 0
    four_star_count: int = 0
    three_star_count: int = 0
    up_five_star_count: int = 0
    off_banner_five_star_count: int = 0
    # 距离上一个五星（含常驻）已垫抽数
    pity_since_last_5star: int = 0
    # 限时剧目专属：当期限定硬保底进度（歪常驻不重置，仅出限定UP归零）
    limited_up_pity: int | None = None
    limited_up_remaining: int | None = None
    # 固定剧目专属：200抽常驻自选进度
    selector_progress: int | None = None
    selector_target: int | None = None
    selector_completed: bool = False
    # 统计均值与概率
    avg_pulls_per_5star: float | None = None
    avg_pulls_per_up_5star: float | None = None
    five_star_rate: float = 0.0
    up_win_rate: float | None = None
    # 理论期望统计
    expected_5star: float = 0.0
    expected_up_5star: float = 0.0
    luck_delta_5star: float = 0.0
    luck_delta_up_5star: float = 0.0
    # 五星历史出货时间轴（按时间正序）
    five_star_history: list[FiveStarEvent] = Field(default_factory=list)


class OverallAnalysis(BaseModel):
    uid: str
    total_pulls: int = 0
    total_5star: int = 0
    total_4star: int = 0
    total_3star: int = 0
    total_up_5star: int = 0
    total_off_banner_5star: int = 0
    overall_5star_rate: float = 0.0
    avg_pulls_per_5star: float | None = None
    avg_pulls_per_up_5star: float | None = None
    up_win_rate: float | None = None
    expected_5star: float = 0.0
    expected_up_5star: float = 0.0
    luck_delta_5star: float = 0.0
    luck_delta_up_5star: float = 0.0
    pools: dict[PoolType, PoolAnalysis] = Field(default_factory=dict)


class CapturedSample(BaseModel):
    id: str
    timestamp: str
    method: str
    url: str
    host: str
    path: str
    query_params: dict[str, Any] = Field(default_factory=dict)
    header_keys: list[str] = Field(default_factory=list)
    request_body_preview: Any = None
    response_status: int = 200
    response_sample: Any = None
    matched_keywords: list[str] = Field(default_factory=list)


class CapturedContext(BaseModel):
    url: str
    method: str = "GET"
    headers: dict[str, str] = Field(default_factory=dict)
    query_params: dict[str, str] = Field(default_factory=dict)
    body: Any = None
    first_page_response: Any = None
    captured_at: str = ""


class UIGFInfo(BaseModel):
    export_timestamp: int
    export_app: str = "SPCardlog"
    export_app_version: str = "0.1.0"
    uigf_version: str = "v4.0-silverpalace"
    game: str = "SilverPalace"


class UIGFExport(BaseModel):
    info: UIGFInfo
    uid: str
    list: list[GachaRecord]
