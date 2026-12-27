from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest

from app.analyzer import analyze_all_pools, analyze_pool, classify_pity_color
from app.config import AppConfig
from app.database import GachaRepository, assign_deterministic_ids, generate_deterministic_id
from app.fetcher import GachaFetcher
from app.mock_data import DEMO_UID, generate_mock_records
from app.models import CapturedContext, GachaRecord, PoolType


def _build_records(
    pool_type: PoolType,
    total_pulls: int,
    five_stars: dict[int, tuple[str, bool]],
    uid: str = "test_uid",
) -> list[GachaRecord]:
    """Helper to create chronological GachaRecord sequence (1-indexed 5-star positions)."""
    base = datetime(2026, 12, 1, 12, 0, 0)
    out: list[GachaRecord] = []
    for i in range(1, total_pulls + 1):
        ts = (base + timedelta(seconds=i)).strftime("%Y-%m-%d %H:%M:%S")
        if i in five_stars:
            name, is_up = five_stars[i]
            rarity = 5
        elif i % 10 == 0:
            name, is_up, rarity = f"四星_{i}", False, 4
        else:
            name, is_up, rarity = f"三星_{i}", False, 3
        out.append(
            GachaRecord(
                uid=uid,
                record_id=f"{uid}_{pool_type}_{i:05d}",
                pool_type=pool_type,
                item_name=name,
                item_type="角色" if "char" in pool_type or pool_type == "beginner" else "动机",
                rarity=rarity,
                is_up=is_up,
                gacha_time=ts,
            )
        )
    return out


class TestLimitedCharOffBannerRule:
    """核心验证：《白银之城》限时剧目歪常驻五星不重置 100 抽限定大保底！"""

    def test_off_banner_at_30_does_not_reset_100_pity(self) -> None:
        # 仅抽 30 抽，第 30 抽歪常驻五星
        records = _build_records("limited_char", 30, {30: ("维克多·灰烬", False)})
        res = analyze_pool("limited_char", records)

        assert res.total_pulls == 30
        assert res.five_star_count == 1
        assert res.off_banner_five_star_count == 1
        assert res.up_five_star_count == 0
        # 距上一个五星归零，但当期限定保底进度仍为 30/100（剩余最多 70 抽必出 UP）
        assert res.pity_since_last_5star == 0
        assert res.limited_up_pity == 30
        assert res.limited_up_remaining == 70
        assert res.five_star_history[0].pity_since_last_5star == 30
        assert res.five_star_history[0].limited_pity_at_pull == 30
        assert res.five_star_history[0].color_tier == "green"

    def test_off_banner_at_30_then_up_at_95_resets_both(self) -> None:
        # 第 30 抽歪常驻，第 95 抽（距上一金 65 抽）出限定 UP 五星，之后再垫 12 抽（共 107 抽）
        records = _build_records(
            "limited_char",
            107,
            {
                30: ("维克多·灰烬", False),
                95: ("奥菲莉亚·银幕", True),
            },
        )
        res = analyze_pool("limited_char", records)

        assert res.total_pulls == 107
        assert res.five_star_count == 2
        assert res.up_five_star_count == 1
        assert res.off_banner_five_star_count == 1

        # 第 1 金：第 30 抽歪常驻
        ev1 = res.five_star_history[0]
        assert ev1.is_up is False
        assert ev1.pity_since_last_5star == 30
        assert ev1.limited_pity_at_pull == 30
        assert ev1.color_tier == "green"

        # 第 2 金：第 95 抽限定 UP（距上一金 65 抽，限定保底计数 95）
        ev2 = res.five_star_history[1]
        assert ev2.is_up is True
        assert ev2.pity_since_last_5star == 65
        assert ev2.limited_pity_at_pull == 95
        assert ev2.color_tier == "orange"

        # 出限定 UP 后两个计数器双双归零，随后又抽了 12 抽
        assert res.pity_since_last_5star == 12
        assert res.limited_up_pity == 12
        assert res.limited_up_remaining == 88
        assert res.avg_pulls_per_5star == 47.5  # (30 + 65) / 2
        assert res.avg_pulls_per_up_5star == 95.0
        assert res.up_win_rate == 50.0

    def test_multiple_off_banners_accumulate_limited_pity(self) -> None:
        # 第 20 抽歪、第 55 抽又歪，随后再抽 15 抽（共 70 抽）
        records = _build_records(
            "limited_char",
            70,
            {
                20: ("维克多·灰烬", False),
                55: ("艾琳·雾钟", False),
            },
        )
        res = analyze_pool("limited_char", records)

        assert res.pity_since_last_5star == 15
        assert res.limited_up_pity == 70
        assert res.limited_up_remaining == 30
        assert res.five_star_history[1].pity_since_last_5star == 35
        assert res.five_star_history[1].limited_pity_at_pull == 55

    def test_hard_pity_at_100_resets_cleanly(self) -> None:
        records = _build_records(
            "limited_char",
            100,
            {
                25: ("维克多·灰烬", False),
                100: ("奥菲莉亚·银幕", True),
            },
        )
        res = analyze_pool("limited_char", records)
        assert res.five_star_history[1].pity_since_last_5star == 75
        assert res.five_star_history[1].color_tier == "red"
        assert res.five_star_history[1].limited_pity_at_pull == 100
        assert res.pity_since_last_5star == 0
        assert res.limited_up_pity == 0
        assert res.limited_up_remaining == 100


class TestOtherPoolsAndColors:
    def test_color_tiers(self) -> None:
        assert classify_pity_color(1) == "green"
        assert classify_pity_color(40) == "green"
        assert classify_pity_color(41) == "orange"
        assert classify_pity_color(70) == "orange"
        assert classify_pity_color(71) == "red"
        assert classify_pity_color(100) == "red"

    def test_standard_char_200_selector_progress(self) -> None:
        # 未满 200 抽
        recs_150 = _build_records("standard_char", 150, {75: ("赫伯特·银栓", False)})
        res_150 = analyze_pool("standard_char", recs_150)
        assert res_150.hard_pity == 80
        assert res_150.pity_since_last_5star == 75
        assert res_150.selector_progress == 150
        assert res_150.selector_target == 200
        assert res_150.selector_completed is False

        # 超过 200 抽封顶显示 200/200 且标记已完成
        recs_220 = _build_records("standard_char", 220, {75: ("赫伯特·银栓", False), 150: ("塞西莉亚·旧约", False)})
        res_220 = analyze_pool("standard_char", recs_220)
        assert res_220.selector_progress == 200
        assert res_220.selector_completed is True

    def test_weapon_and_beginner_hard_pities(self) -> None:
        lw = analyze_pool("limited_weapon", _build_records("limited_weapon", 45, {}))
        sw = analyze_pool("standard_weapon", _build_records("standard_weapon", 20, {}))
        bg = analyze_pool("beginner", _build_records("beginner", 50, {42: ("伦纳德·黑鸦", False)}))

        assert lw.hard_pity == 80 and lw.pity_since_last_5star == 45
        assert sw.hard_pity == 80 and sw.pity_since_last_5star == 20
        assert bg.hard_pity == 50 and bg.pity_since_last_5star == 8

    def test_mock_dataset_exact_expectations(self) -> None:
        records = generate_mock_records(DEMO_UID)
        overall = analyze_all_pools(DEMO_UID, records)
        lc = overall.pools["limited_char"]

        assert lc.total_pulls == 163
        assert lc.five_star_count == 4
        assert lc.pity_since_last_5star == 18
        assert lc.limited_up_pity == 45
        assert lc.limited_up_remaining == 55
        assert overall.pools["standard_char"].selector_progress == 156


class TestDatabaseDeduplicationAndUIGF:
    def test_deterministic_id_and_dedup(self, tmp_path: Path) -> None:
        db_file = tmp_path / "test.db"
        repo = GachaRepository(db_file)

        # 同一秒内连抽 3 次且接口无 record_id
        raw_items = [
            {
                "uid": "u1",
                "pool_type": "limited_char",
                "item_name": "铁质袖剑",
                "rarity": 3,
                "gacha_time": "2026-12-20 10:00:00",
            },
            {
                "uid": "u1",
                "pool_type": "limited_char",
                "item_name": "巴顿·怀表",
                "rarity": 4,
                "gacha_time": "2026-12-20 10:00:00",
            },
            {
                "uid": "u1",
                "pool_type": "limited_char",
                "item_name": "奥菲莉亚·银幕",
                "rarity": 5,
                "is_up": True,
                "gacha_time": "2026-12-20 10:00:00",
            },
        ]
        recs = assign_deterministic_ids(raw_items)
        assert recs[0].record_id == generate_deterministic_id("u1", "limited_char", "2026-12-20 10:00:00", 0)
        assert recs[1].record_id == generate_deterministic_id("u1", "limited_char", "2026-12-20 10:00:00", 1)
        assert recs[2].record_id == generate_deterministic_id("u1", "limited_char", "2026-12-20 10:00:00", 2)

        ins1, skp1 = repo.upsert_records(recs)
        assert (ins1, skp1) == (3, 0)

        # 再次导入相同记录应 100% 跳过，不产生重复
        ins2, skp2 = repo.upsert_records(recs)
        assert (ins2, skp2) == (0, 3)

        # 导出 UIGF 并导入到新库
        exported = repo.export_uigf("u1").model_dump(mode="json")
        repo2 = GachaRepository(tmp_path / "test2.db")
        res = repo2.import_uigf(exported)
        assert res["inserted"] == 3
        assert res["skipped"] == 0

        # 重复导入 UIGF 仍去重
        res_again = repo2.import_uigf(exported)
        assert res_again["inserted"] == 0
        assert res_again["skipped"] == 3


@pytest.mark.asyncio
async def test_async_fetcher_pagination_and_incremental_stop(tmp_path: Path) -> None:
    cfg = AppConfig()
    cfg.proxy.target_api.request_interval_ms = 50
    repo = GachaRepository(tmp_path / "fetch.db")

    # 预先存入一条历史记录，验证翻到该页时增量衔接停止
    repo.upsert_records(
        [
            GachaRecord(
                uid="999",
                record_id="old_id_1",
                pool_type="limited_char",
                item_name="维克多·灰烬",
                item_type="角色",
                rarity=5,
                is_up=False,
                gacha_time="2026-11-01 10:00:00",
            )
        ]
    )

    call_log: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        pool_code = request.url.params.get("pool_type", "1")
        page = request.url.params.get("page", "1")
        call_log.append((pool_code, page))

        if pool_code == "1" and page == "1":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "list": [
                            {
                                "id": "new_id_1",
                                "uid": "999",
                                "item_name": "奥菲莉亚·银幕",
                                "item_type": "角色",
                                "rarity": 5,
                                "is_up": True,
                                "gacha_time": "2026-12-25 10:00:00",
                            }
                        ]
                    }
                },
            )
        if pool_code == "1" and page == "2":
            # 该页全部为已入库旧记录，应立即停止该池翻页（不会请求第 3 页）
            return httpx.Response(
                200,
                json={
                    "data": {
                        "list": [
                            {
                                "id": "old_id_1",
                                "uid": "999",
                                "item_name": "维克多·灰烬",
                                "item_type": "角色",
                                "rarity": 5,
                                "is_up": False,
                                "gacha_time": "2026-11-01 10:00:00",
                            }
                        ]
                    }
                },
            )
        return httpx.Response(200, json={"data": {"list": []}})

    transport = httpx.MockTransport(handler)
    fetcher = GachaFetcher(cfg, repo)
    ctx = CapturedContext(
        url="https://api.silverpalace.example/v1/gacha/history?pool_type=1&page=1&uid=999",
        method="GET",
        headers={"Authorization": "Bearer fake-token", "Host": "api.silverpalace.example"},
        query_params={"pool_type": "1", "page": "1", "uid": "999"},
    )

    async with httpx.AsyncClient(transport=transport) as client:
        status = await fetcher.fetch_all_pools(ctx, client=client)

    assert status["status"] == "completed"
    assert status["total_inserted"] == 1
    assert status["total_skipped"] == 1
    # 确认卡池 1 停在第 2 页，未继续请求第 3 页
    assert ("1", "3") not in call_log
    # 确认 5 个卡池均已遍历
    assert all((str(p), "1") in call_log for p in range(1, 6))
    assert repo.count_records(uid="999", pool_type="limited_char") == 2


def test_silver_palace_real_level_decoding() -> None:
    from app.config import ResponseMappingConfig
    from app.fetcher import parse_api_records

    mapping = ResponseMappingConfig(
        list_path="data.log_data",
        name_field="item_name",
        item_type_field="item_type_name",
        rarity_field="level",
        time_field="date",
        pool_field="pool_type_name",
    )
    payload = {
        "code": 0,
        "data": {
            "log_data": [
                {"pool_type_name": "限时剧目", "item_name": "醇厚之谜", "item_type_name": "动机", "date": "2026-12-17 17:16:11", "level": 0},
                {"pool_type_name": "限时剧目", "item_name": "古科", "item_type_name": "角色", "date": "2026-12-17 17:15:13", "level": 1},
                {"pool_type_name": "限时独白", "item_name": "假真心之谜", "item_type_name": "动机", "date": "2026-12-22 16:27:53", "level": 2},
                {"pool_type_name": "限时剧目", "item_name": "某常驻五星", "item_type_name": "角色", "date": "2026-12-22 16:30:00", "level": 3},
                {"pool_type_name": "限时独白", "item_name": "石中流火之谜", "item_type_name": "动机", "date": "2026-12-22 16:35:47", "level": 4},
            ]
        },
    }
    recs = parse_api_records(payload, "limited_char", "1002122802", mapping, [], [])
    assert [(r.rarity, r.is_up) for r in recs] == [
        (3, False),
        (4, False),
        (4, True),
        (5, False),
        (5, True),
    ]


@pytest.mark.asyncio
async def test_silver_palace_cross_page_10pull_no_collision(tmp_path: Path) -> None:
    """Verify a 10-pull split across two 5-item pages with identical timestamps keeps all 10 records."""
    cfg = AppConfig()
    cfg.proxy.target_api.pool_param = ""
    cfg.proxy.target_api.request_interval_ms = 50
    cfg.proxy.target_api.response_mapping.list_path = "data.log_data"
    cfg.proxy.target_api.response_mapping.name_field = "item_name"
    cfg.proxy.target_api.response_mapping.item_type_field = "item_type_name"
    cfg.proxy.target_api.response_mapping.rarity_field = "level"
    cfg.proxy.target_api.response_mapping.time_field = "date"
    cfg.proxy.target_api.response_mapping.pool_field = "pool_type_name"

    repo = GachaRepository(tmp_path / "tenpull.db")
    same_ts = "2026-12-26 09:53:10"
    page1_resp = {
        "code": 0,
        "data": {
            "total_page": 2,
            "next_cursor": "cur_2",
            "log_data": [
                {"pool_type_name": "固定独白", "item_name": f"物品_{i}", "item_type_name": "动机", "date": same_ts, "level": 0}
                for i in range(5)
            ],
        },
    }
    page2_resp = {
        "code": 0,
        "data": {
            "total_page": 2,
            "next_cursor": "",
            "log_data": [
                {"pool_type_name": "固定独白", "item_name": f"物品_{i}", "item_type_name": "动机", "date": same_ts, "level": 0}
                for i in range(5, 10)
            ],
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("page") == "2":
            return httpx.Response(200, json=page2_resp)
        return httpx.Response(200, json=page1_resp)

    fetcher = GachaFetcher(cfg, repo)
    ctx = CapturedContext(
        url="https://pd-release-cn-gacha.happyelement.com.cn/server/index.php/gacha/get_list?page=1&cursor=",
        method="GET",
        headers={"Authorization": "Bearer test-token"},
        query_params={"uid": "1002122802"},
        first_page_response=page1_resp,
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        st = await fetcher.fetch_all_pools(ctx, client=client)

    assert st["status"] == "completed"
    assert st["total_inserted"] == 10
    assert repo.count_records(uid="1002122802", pool_type="standard_weapon") == 10


def test_sniffer_host_whitelist_and_query_sanitization() -> None:
    from app.proxy_addon import _is_host_allowed, _sanitize_query_params, _sanitize_url

    allowed = ["happyelement.com.cn", "leyuansu.com"]
    assert _is_host_allowed("pd-release-cn-gacha.happyelement.com.cn", allowed) is True
    assert _is_host_allowed("etlog.leyuansu.com:443", allowed) is True
    assert _is_host_allowed("api.bilibili.com", allowed) is False
    assert _is_host_allowed("evil-leyuansu.com", allowed) is False

    safe_qs = _sanitize_query_params({"page": "1", "ticket": "secret123", "sign": "abc", "role_id": "1001"})
    assert safe_qs["page"] == "1"
    assert safe_qs["role_id"] == "1001"
    assert safe_qs["ticket"] == "***"
    assert safe_qs["sign"] == "***"

    safe_u = _sanitize_url("https://pd-release-cn-gacha.happyelement.com.cn/gacha/redirect?role_id=1001&ticket=secret&sign=xyz")
    assert "secret" not in safe_u
    assert "xyz" not in safe_u
    assert "role_id=1001" in safe_u


def test_multi_account_uigf_export_import_merge(tmp_path: Path) -> None:
    repo1 = GachaRepository(tmp_path / "pc1.db")
    recs_a_old = _build_records("limited_char", 5, {}, uid="uid_A")
    recs_b = _build_records("limited_weapon", 4, {}, uid="uid_B")
    repo1.upsert_records(recs_a_old + recs_b)

    # Export all accounts from PC 1
    backup_all = repo1.export_all_uigf()
    assert len(backup_all["profiles"]) == 2

    # PC 2 has newer records for uid_A (overlapping + new)
    repo2 = GachaRepository(tmp_path / "pc2.db")
    recs_a_new = _build_records("limited_char", 8, {}, uid="uid_A")  # 1..5 overlap, 6..8 new
    repo2.upsert_records(recs_a_new)

    # Import PC 1 multi-account backup into PC 2 -> uid_A keeps all 8 without duplicates, uid_B adds all 4
    res = repo2.import_uigf(backup_all)
    assert res["inserted"] == 4  # only uid_B's 4 records are new
    assert res["skipped"] == 5   # uid_A's 5 records cleanly deduplicated
    assert set(repo2.list_uids()) == {"uid_A", "uid_B"}
    assert repo2.count_records(uid="uid_A") == 8
    assert repo2.count_records(uid="uid_B") == 4


def test_global_multilingual_pool_and_item_normalization() -> None:
    from app.models import normalize_item_type, normalize_pool_type

    # Traditional Chinese
    assert normalize_pool_type("限時劇目") == "limited_char"
    assert normalize_pool_type("限時獨白") == "limited_weapon"
    assert normalize_pool_type("固定劇目") == "standard_char"
    assert normalize_pool_type("固定獨白") == "standard_weapon"

    # English (Global)
    assert normalize_pool_type("Limited Repertoire") == "limited_char"
    assert normalize_pool_type("Limited Monologue") == "limited_weapon"
    assert normalize_pool_type("Permanent Repertoire") == "standard_char"
    assert normalize_pool_type("Standard Monologue") == "standard_weapon"

    # Japanese
    assert normalize_pool_type("限定劇目") == "limited_char"
    assert normalize_pool_type("限定独白") == "limited_weapon"

    # Item types
    assert normalize_item_type("動機") == "动机"
    assert normalize_item_type("Motive") == "动机"
    assert normalize_item_type("Character") == "角色"
