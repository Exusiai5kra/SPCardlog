from __future__ import annotations

import json
from datetime import datetime, timedelta

from app.database import generate_deterministic_id
from app.models import GachaRecord, PoolType

DEMO_UID = "100860001"

FOUR_STAR_CHARS = [
    "克拉拉·煤灯",
    "巴顿·怀表",
    "菲比·雨伞",
    "诺亚·信笺",
    "玛格丽特·丝绒",
]

FOUR_STAR_WEAPONS = [
    "黄铜六分仪",
    "雾夜手杖",
    "银壳左轮",
    "旧城密匙",
    "镀金单筒镜",
]

THREE_STAR_WEAPONS = [
    "铁质袖剑",
    "老旧怀表",
    "煤油提灯",
    "廉价钢笔",
    "侦探笔记残页",
    "铜制放大镜",
]


def _make_pool_records(
    uid: str,
    pool_type: PoolType,
    total_pulls: int,
    five_star_plan: dict[int, tuple[str, str, bool]],
    start_time: datetime,
    default_item_type: str,
) -> list[GachaRecord]:
    """Generate deterministic mock records with exact 5-star placements (1-indexed)."""
    records: list[GachaRecord] = []
    four_star_pool = FOUR_STAR_CHARS if default_item_type == "角色" else FOUR_STAR_WEAPONS

    for i in range(1, total_pulls + 1):
        # Simulate 10-pulls grouped by minute
        batch_idx = (i - 1) // 10
        seq_in_batch = (i - 1) % 10
        ts = (start_time + timedelta(minutes=batch_idx * 3, seconds=batch_idx % 5)).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        record_id = generate_deterministic_id(uid, pool_type, ts, seq_in_batch)

        if i in five_star_plan:
            name, item_type, is_up = five_star_plan[i]
            rarity = 5
        elif i % 10 == 0:
            name = four_star_pool[(i // 10) % len(four_star_pool)]
            item_type = default_item_type
            rarity = 4
            is_up = False
        else:
            name = THREE_STAR_WEAPONS[i % len(THREE_STAR_WEAPONS)]
            item_type = "动机"
            rarity = 3
            is_up = False

        raw = {
            "mock": True,
            "pull_index": i,
            "pool_type": pool_type,
            "item_name": name,
            "rarity": rarity,
            "is_up": is_up,
            "gacha_time": ts,
        }
        records.append(
            GachaRecord(
                uid=uid,
                record_id=record_id,
                pool_type=pool_type,
                item_name=name,
                item_type=item_type,
                rarity=rarity,
                is_up=is_up,
                gacha_time=ts,
                raw_json=json.dumps(raw, ensure_ascii=False),
            )
        )
    return records


def generate_mock_records(uid: str = DEMO_UID) -> list[GachaRecord]:
    """Generate comprehensive Silver Palace mock records showcasing edge cases:

    - 限时剧目 (limited_char): 163 pulls total
        * Pull #30: Off-banner 5-star (维克多·灰烬, is_up=False) -> does NOT reset 100-pull UP counter!
        * Pull #95: Limited UP 5-star (奥菲莉亚·银幕, is_up=True) -> resets both counters (65 since last 5*, 95 limited UP pity)
        * Pull #118: Limited UP 5-star (阿加莎·红雾, is_up=True) -> 23 pulls (green)
        * Pull #145: Off-banner 5-star (艾琳·雾钟, is_up=False) -> 27 pulls (green), limited UP counter stays 27!
        * Pulls #146..163 (18 pulls): pity_since_last_5star = 18, limited_up_pity = 45 / 100 (remaining 55)
    - 限时独白 (limited_weapon): 92 pulls total
        * Pull #62: Limited UP 5-star weapon (银幕的叹息, is_up=True) -> 62 pulls (orange)
        * Current pity: 30 / 80
    - 固定剧目 (standard_char): 156 pulls total
        * Pull #74: Standard 5-star (赫伯特·银栓) -> 74 pulls (red)
        * Pull #132: Standard 5-star (塞西莉亚·旧约) -> 58 pulls (orange)
        * Current pity: 24 / 80, 200-pull selector progress: 156 / 200
    - 固定独白 (standard_weapon): 48 pulls total
        * Pull #36: Standard 5-star weapon (雾钟的回响) -> 36 pulls (green)
        * Current pity: 12 / 80
    - 新手池 (beginner): 50 pulls total
        * Pull #42: Standard 5-star (伦纳德·黑鸦) -> 42 pulls (orange)
        * Current pity: 8 / 50
    """
    base_time = datetime(2026, 12, 1, 20, 0, 0)
    records: list[GachaRecord] = []

    records.extend(
        _make_pool_records(
            uid=uid,
            pool_type="limited_char",
            total_pulls=163,
            five_star_plan={
                30: ("维克多·灰烬", "角色", False),
                95: ("奥菲莉亚·银幕", "角色", True),
                118: ("阿加莎·红雾", "角色", True),
                145: ("艾琳·雾钟", "角色", False),
            },
            start_time=base_time,
            default_item_type="角色",
        )
    )

    records.extend(
        _make_pool_records(
            uid=uid,
            pool_type="limited_weapon",
            total_pulls=92,
            five_star_plan={
                62: ("银幕的叹息", "动机", True),
            },
            start_time=base_time + timedelta(days=2),
            default_item_type="动机",
        )
    )

    records.extend(
        _make_pool_records(
            uid=uid,
            pool_type="standard_char",
            total_pulls=156,
            five_star_plan={
                74: ("赫伯特·银栓", "角色", False),
                132: ("塞西莉亚·旧约", "角色", False),
            },
            start_time=base_time + timedelta(days=4),
            default_item_type="角色",
        )
    )

    records.extend(
        _make_pool_records(
            uid=uid,
            pool_type="standard_weapon",
            total_pulls=48,
            five_star_plan={
                36: ("雾钟的回响", "动机", False),
            },
            start_time=base_time + timedelta(days=6),
            default_item_type="动机",
        )
    )

    records.extend(
        _make_pool_records(
            uid=uid,
            pool_type="beginner",
            total_pulls=50,
            five_star_plan={
                42: ("伦纳德·黑鸦", "角色", False),
            },
            start_time=base_time + timedelta(days=1),
            default_item_type="角色",
        )
    )

    return records
