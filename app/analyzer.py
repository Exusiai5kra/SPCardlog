from __future__ import annotations

from collections import defaultdict
from typing import Iterable, Literal

from app.models import (
    POOL_META,
    POOL_ORDER,
    FiveStarEvent,
    GachaRecord,
    OverallAnalysis,
    PoolAnalysis,
    PoolType,
)


def classify_pity_color(pity_pulls: int) -> Literal["green", "orange", "red"]:
    """Color tier for 5-star pull count: <=40 green, 41-70 orange, >70 red."""
    if pity_pulls <= 40:
        return "green"
    if pity_pulls <= 70:
        return "orange"
    return "red"


def analyze_pool(pool_type: PoolType, records: Iterable[GachaRecord]) -> PoolAnalysis:
    """Analyze a single Silver Palace gacha pool in chronological order.

    Crucial Silver Palace rule for `limited_char` (限时剧目):
    - Hard pity for the featured limited 5-star is 100 pulls.
    - Pulling an off-banner (standard) 5-star (`rarity == 5 and not is_up`)
      resets `pity_since_last_5star` to 0, but DOES NOT reset `limited_up_pity`!
    - Only pulling a featured limited UP 5-star (`rarity == 5 and is_up`) resets
      `limited_up_pity` back to 0.
    """
    meta = POOL_META[pool_type]
    # Sort chronologically by gacha_time then record_id to guarantee deterministic order
    ordered = sorted(records, key=lambda r: (r.gacha_time, r.record_id))

    total_pulls = len(ordered)
    five_star_count = 0
    four_star_count = 0
    three_star_count = 0
    up_five_star_count = 0
    off_banner_five_star_count = 0

    pity_since_last_5star = 0
    limited_up_pity = 0
    up_pulls_spent_list: list[int] = []
    five_star_pulls_spent_list: list[int] = []
    five_star_history: list[FiveStarEvent] = []

    for idx, rec in enumerate(ordered, start=1):
        pity_since_last_5star += 1
        if meta.has_limited_up_counter:
            limited_up_pity += 1

        if rec.rarity == 5:
            five_star_count += 1
            five_star_pulls_spent_list.append(pity_since_last_5star)

            limited_pity_snapshot: int | None = None
            if meta.has_limited_up_counter:
                limited_pity_snapshot = limited_up_pity

            if rec.is_up:
                up_five_star_count += 1
                if meta.has_limited_up_counter:
                    up_pulls_spent_list.append(limited_up_pity)
                else:
                    up_pulls_spent_list.append(pity_since_last_5star)
            else:
                off_banner_five_star_count += 1

            five_star_history.append(
                FiveStarEvent(
                    record_id=rec.record_id,
                    item_name=rec.item_name,
                    item_type=rec.item_type,
                    is_up=rec.is_up,
                    gacha_time=rec.gacha_time,
                    pity_since_last_5star=pity_since_last_5star,
                    limited_pity_at_pull=limited_pity_snapshot,
                    pull_index=idx,
                    color_tier=classify_pity_color(pity_since_last_5star),
                )
            )

            # Any 5-star resets pity_since_last_5star
            pity_since_last_5star = 0

            # In limited_char, ONLY an UP 5-star resets limited_up_pity;
            # off-banner 5-stars do NOT reset the 100-pull limited guarantee.
            if meta.has_limited_up_counter:
                if rec.is_up or meta.off_banner_resets_up_pity:
                    limited_up_pity = 0

        elif rec.rarity == 4:
            four_star_count += 1
        else:
            three_star_count += 1

    avg_5star = (
        round(sum(five_star_pulls_spent_list) / len(five_star_pulls_spent_list), 2)
        if five_star_pulls_spent_list
        else None
    )
    avg_up_5star = (
        round(sum(up_pulls_spent_list) / len(up_pulls_spent_list), 2)
        if up_pulls_spent_list
        else None
    )
    five_star_rate = round((five_star_count / total_pulls) * 100, 2) if total_pulls > 0 else 0.0

    up_win_rate: float | None = None
    if pool_type in ("limited_char", "limited_weapon") and five_star_count > 0:
        up_win_rate = round((up_five_star_count / five_star_count) * 100, 2)

    limited_up_pity_out: int | None = None
    limited_up_remaining_out: int | None = None
    if meta.has_limited_up_counter:
        limited_up_pity_out = limited_up_pity
        limited_up_remaining_out = max(0, meta.hard_pity - limited_up_pity)

    selector_progress: int | None = None
    selector_target: int | None = meta.selector_target
    selector_completed = False
    if meta.selector_target is not None:
        selector_progress = min(total_pulls, meta.selector_target)
        selector_completed = total_pulls >= meta.selector_target

    expected_5star = round(total_pulls * meta.expected_5star_rate, 2)
    expected_up_5star = round(total_pulls * meta.expected_up_rate, 2)
    luck_delta_5star = round(five_star_count - expected_5star, 2)
    luck_delta_up_5star = round(up_five_star_count - expected_up_5star, 2)

    return PoolAnalysis(
        pool_type=pool_type,
        pool_name=meta.name,
        subtitle=meta.subtitle,
        hard_pity=meta.hard_pity,
        total_pulls=total_pulls,
        five_star_count=five_star_count,
        four_star_count=four_star_count,
        three_star_count=three_star_count,
        up_five_star_count=up_five_star_count,
        off_banner_five_star_count=off_banner_five_star_count,
        pity_since_last_5star=pity_since_last_5star,
        limited_up_pity=limited_up_pity_out,
        limited_up_remaining=limited_up_remaining_out,
        selector_progress=selector_progress,
        selector_target=selector_target,
        selector_completed=selector_completed,
        avg_pulls_per_5star=avg_5star,
        avg_pulls_per_up_5star=avg_up_5star,
        five_star_rate=five_star_rate,
        up_win_rate=up_win_rate,
        expected_5star=expected_5star,
        expected_up_5star=expected_up_5star,
        luck_delta_5star=luck_delta_5star,
        luck_delta_up_5star=luck_delta_up_5star,
        five_star_history=five_star_history,
    )


def analyze_all_pools(uid: str, records: Iterable[GachaRecord]) -> OverallAnalysis:
    """Analyze all 5 Silver Palace pools and compute overall statistics."""
    grouped: dict[PoolType, list[GachaRecord]] = defaultdict(list)
    for rec in records:
        grouped[rec.pool_type].append(rec)

    pools: dict[PoolType, PoolAnalysis] = {}
    total_pulls = 0
    total_5star = 0
    total_4star = 0
    total_3star = 0
    total_up_5star = 0
    total_off_banner_5star = 0
    all_5star_pities: list[int] = []
    limited_up_pities: list[int] = []
    limited_total_5star = 0

    for pool_key in POOL_ORDER:
        analysis = analyze_pool(pool_key, grouped.get(pool_key, []))
        pools[pool_key] = analysis

        total_pulls += analysis.total_pulls
        total_5star += analysis.five_star_count
        total_4star += analysis.four_star_count
        total_3star += analysis.three_star_count
        total_up_5star += analysis.up_five_star_count
        total_off_banner_5star += analysis.off_banner_five_star_count

        for ev in analysis.five_star_history:
            all_5star_pities.append(ev.pity_since_last_5star)
            if pool_key in ("limited_char", "limited_weapon"):
                limited_total_5star += 1
                if ev.is_up:
                    if ev.limited_pity_at_pull is not None:
                        limited_up_pities.append(ev.limited_pity_at_pull)
                    else:
                        limited_up_pities.append(ev.pity_since_last_5star)

    overall_5star_rate = round((total_5star / total_pulls) * 100, 2) if total_pulls > 0 else 0.0
    avg_pulls_per_5star = (
        round(sum(all_5star_pities) / len(all_5star_pities), 2) if all_5star_pities else None
    )
    avg_pulls_per_up_5star = (
        round(sum(limited_up_pities) / len(limited_up_pities), 2) if limited_up_pities else None
    )
    up_win_rate = (
        round((total_up_5star / limited_total_5star) * 100, 2) if limited_total_5star > 0 else None
    )
    expected_5star = round(sum(p.expected_5star for p in pools.values()), 2)
    expected_up_5star = round(sum(p.expected_up_5star for p in pools.values()), 2)
    luck_delta_5star = round(total_5star - expected_5star, 2)
    luck_delta_up_5star = round(total_up_5star - expected_up_5star, 2)

    return OverallAnalysis(
        uid=uid,
        total_pulls=total_pulls,
        total_5star=total_5star,
        total_4star=total_4star,
        total_3star=total_3star,
        total_up_5star=total_up_5star,
        total_off_banner_5star=total_off_banner_5star,
        overall_5star_rate=overall_5star_rate,
        avg_pulls_per_5star=avg_pulls_per_5star,
        avg_pulls_per_up_5star=avg_pulls_per_up_5star,
        up_win_rate=up_win_rate,
        expected_5star=expected_5star,
        expected_up_5star=expected_up_5star,
        luck_delta_5star=luck_delta_5star,
        luck_delta_up_5star=luck_delta_up_5star,
        pools=pools,
    )
