from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import defaultdict
from datetime import datetime
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx

from app.config import AppConfig, ResponseMappingConfig
from app.database import GachaRepository, assign_deterministic_ids
from app.game_locator import detect_latest_role_info
from app.models import CapturedContext, GachaRecord, PoolType, normalize_item_type, normalize_pool_type

logger = logging.getLogger("spcardlog.fetcher")

HOP_BY_HOP_HEADERS = {
    "host",
    "content-length",
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "accept-encoding",
}


def extract_by_dot_path(payload: Any, dot_path: str) -> Any:
    """Traverse nested dict using dot-separated path (e.g. 'data.list')."""
    current = payload
    if not dot_path:
        return current
    for part in dot_path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def sanitize_headers_for_httpx(headers: dict[str, str]) -> dict[str, str]:
    return {
        k: v
        for k, v in headers.items()
        if k.lower() not in HOP_BY_HOP_HEADERS
    }


def parse_api_records(
    response_json: Any,
    fallback_pool: PoolType,
    fallback_uid: str,
    mapping: ResponseMappingConfig,
    limited_5star_items: list[str],
    standard_5star_items: list[str],
    seq_counter: dict[tuple[str, str, str], int] | None = None,
) -> list[GachaRecord]:
    """Parse game API response JSON into normalized GachaRecord list."""
    raw_list = extract_by_dot_path(response_json, mapping.list_path)
    if not isinstance(raw_list, list):
        return []

    normalized_items: list[dict[str, Any]] = []
    for entry in raw_list:
        if not isinstance(entry, dict):
            continue

        item_name = str(entry.get(mapping.name_field, "未知物品"))
        rarity_raw = entry.get(mapping.rarity_field, 3)

        # Silver Palace real API uses `level` in 0..4:
        # 0=normal(3*), 1=purple(4*), 2=purple-up(4* UP), 3=yellow(5* off-banner), 4=yellow-up(5* UP)
        if mapping.rarity_field == "level" and rarity_raw is not None:
            try:
                lvl = int(rarity_raw)
            except (TypeError, ValueError):
                lvl = 0
            level_map: dict[int, tuple[int, bool]] = {
                0: (3, False),
                1: (4, False),
                2: (4, True),
                3: (5, False),
                4: (5, True),
            }
            rarity, is_up = level_map.get(lvl, (3, False))
        else:
            try:
                rarity = int(rarity_raw)
            except (TypeError, ValueError):
                rarity = 3
            rarity = max(3, min(5, rarity))

            # Determine is_up
            if mapping.is_up_field in entry and entry[mapping.is_up_field] is not None:
                raw_up = entry[mapping.is_up_field]
                if isinstance(raw_up, bool):
                    is_up = raw_up
                elif isinstance(raw_up, (int, float)):
                    is_up = bool(raw_up)
                else:
                    is_up = str(raw_up).strip().lower() in ("1", "true", "yes", "up")
            else:
                if rarity == 5 and item_name in limited_5star_items:
                    is_up = True
                elif rarity == 5 and item_name in standard_5star_items:
                    is_up = False
                else:
                    is_up = False

        raw_pool = entry.get(mapping.pool_field)
        try:
            pool_type = normalize_pool_type(str(raw_pool)) if raw_pool is not None else fallback_pool
        except ValueError:
            pool_type = fallback_pool

        uid = str(entry.get(mapping.uid_field) or fallback_uid or "default_uid")
        gacha_time = str(entry.get(mapping.time_field) or datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        item_type = normalize_item_type(str(entry.get(mapping.item_type_field) or "角色"))
        record_id = str(entry.get(mapping.id_field) or "").strip()

        normalized_items.append(
            {
                "uid": uid,
                "record_id": record_id,
                "pool_type": pool_type,
                "item_name": item_name,
                "item_type": item_type,
                "rarity": rarity,
                "is_up": is_up,
                "gacha_time": gacha_time,
                "raw_json": json.dumps(entry, ensure_ascii=False),
            }
        )

    return assign_deterministic_ids(normalized_items, seq_counter=seq_counter)


class GachaFetcher:
    """Async background fetcher that reuses captured session credentials across all 5 pools."""

    def __init__(self, config: AppConfig, repo: GachaRepository) -> None:
        self.config = config
        self.repo = repo
        self._lock = asyncio.Lock()
        self._state: dict[str, Any] = {
            "status": "idle",  # idle | running | completed | error
            "current_pool": "",
            "current_page": 0,
            "total_fetched": 0,
            "total_inserted": 0,
            "total_skipped": 0,
            "last_uid": "",
            "logs": [],
            "error": None,
            "started_at": None,
            "finished_at": None,
        }

    def status(self) -> dict[str, Any]:
        return dict(self._state)

    def _log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        logger.info(line)
        self._state["logs"].append(line)
        if len(self._state["logs"]) > 100:
            self._state["logs"] = self._state["logs"][-100:]

    async def fetch_all_pools(
        self,
        context: CapturedContext,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """Iterate through pools using captured headers/tokens at 400ms intervals."""
        async with self._lock:
            return await self._fetch_all_pools_locked(context, client=client)

    async def _fetch_all_pools_locked(
        self,
        context: CapturedContext,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        target_cfg = self.config.proxy.target_api
        mapping = target_cfg.response_mapping
        interval_sec = max(0.05, target_cfg.request_interval_ms / 1000.0)

        self._state.update(
            {
                "status": "running",
                "current_pool": "",
                "current_page": 0,
                "total_fetched": 0,
                "total_inserted": 0,
                "total_skipped": 0,
                "logs": [],
                "error": None,
                "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "finished_at": None,
            }
        )
        self._log(f"已捕获会话凭证，准备后台全量拉取 5 个卡池（间隔 {target_cfg.request_interval_ms}ms）")

        parsed_url = urlparse(context.url)
        base_url = urlunparse((parsed_url.scheme, parsed_url.netloc, parsed_url.path, "", "", ""))
        headers = sanitize_headers_for_httpx(context.headers)
        role_info = detect_latest_role_info()
        detected_uid = str(context.query_params.get("uid") or role_info.get("role_id") or "silver_detective")

        # Real Silver Palace /server/index.php/gacha/get_list uses a pool-scoped Bearer token + next_cursor pagination
        is_silver_palace_cursor_api = (
            "/gacha/get_list" in parsed_url.path.lower() or not target_cfg.pool_param
        )

        owns_client = client is None
        # trust_env=False prevents httpx from looping back through our own 127.0.0.1:8899 system proxy
        async_client = client or httpx.AsyncClient(timeout=15.0, trust_env=False)
        try:
            if is_silver_palace_cursor_api:
                await self._fetch_silver_palace_cursor_pages(
                    base_url=base_url,
                    headers=headers,
                    context=context,
                    detected_uid=detected_uid,
                    interval_sec=interval_sec,
                    async_client=async_client,
                )
            else:
                await self._fetch_multi_pool_generic(
                    base_url=base_url,
                    headers=headers,
                    context=context,
                    detected_uid=detected_uid,
                    interval_sec=interval_sec,
                    async_client=async_client,
                )

            self._state["status"] = "completed"
            self._state["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._log(
                f"全量拉取完成！共拉取 {self._state['total_fetched']} 条，"
                f"新增入库 {self._state['total_inserted']} 条，去重跳过 {self._state['total_skipped']} 条。"
            )
        except Exception as exc:
            logger.exception("Error during async gacha fetch: %s", exc)
            self._state["status"] = "error"
            self._state["error"] = str(exc)
            self._state["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._log(f"拉取异常中止：{exc}")
        finally:
            if owns_client:
                await async_client.aclose()

        return self.status()

    async def _fetch_silver_palace_cursor_pages(
        self,
        base_url: str,
        headers: dict[str, str],
        context: CapturedContext,
        detected_uid: str,
        interval_sec: float,
        async_client: httpx.AsyncClient,
    ) -> None:
        """Paginate Silver Palace's real /server/index.php/gacha/get_list using Bearer token + next_cursor."""
        target_cfg = self.config.proxy.target_api
        mapping = target_cfg.response_mapping
        next_cursor = ""
        total_pages = target_cfg.max_pages_per_pool
        start_page = 1
        # Snapshot pre-existing IDs BEFORE this fetch, and share seq_counter across all pages
        # so 10-pulls spanning two 5-item pages with identical timestamps get seq 0..9 cleanly.
        pre_existing_ids: set[str] | None = None
        seq_counter: dict[tuple[str, str, str], int] = defaultdict(int)

        # Process page 1 immediately if already captured in first_page_response
        if context.first_page_response is not None:
            first_records = parse_api_records(
                context.first_page_response,
                fallback_pool="limited_char",
                fallback_uid=detected_uid,
                mapping=mapping,
                limited_5star_items=self.config.game.limited_5star_items,
                standard_5star_items=self.config.game.standard_5star_items,
                seq_counter=seq_counter,
            )
            raw_total = extract_by_dot_path(context.first_page_response, mapping.total_page_path)
            if raw_total is not None:
                try:
                    total_pages = min(target_cfg.max_pages_per_pool, max(1, int(raw_total)))
                except (TypeError, ValueError):
                    pass
            raw_cursor = extract_by_dot_path(context.first_page_response, mapping.next_cursor_path)
            next_cursor = str(raw_cursor) if raw_cursor is not None else ""

            if first_records:
                pool_type = first_records[0].pool_type
                self._state["current_pool"] = pool_type
                self._state["last_uid"] = detected_uid
                pre_existing_ids = self.repo.get_existing_ids(detected_uid, pool_type)
                # Only allow early incremental stop if local DB already appears complete for total_pages
                min_expected_records = max(0, (total_pages - 1) * 5)
                can_stop_early = len(pre_existing_ids) >= min_expected_records
                all_known = all(r.record_id in pre_existing_ids for r in first_records)
                ins, skp = self.repo.upsert_records(first_records)
                self._state["total_fetched"] += len(first_records)
                self._state["total_inserted"] += ins
                self._state["total_skipped"] += skp
                self._log(
                    f"[{pool_type}] 第 1/{total_pages} 页已解析（UID={detected_uid}）：新增 {ins} / 跳过 {skp}"
                )
                if can_stop_early and all_known and ins == 0:
                    self._log(f"[{pool_type}] 第 1 页已衔接本地最新记录，停止翻页。")
                    return
                if not can_stop_early and all_known and ins == 0:
                    self._log(
                        f"[{pool_type}] 本地记录尚不完整（{len(pre_existing_ids)} 条 < 预计 {min_expected_records}+ 条），继续补齐剩余页..."
                    )
                start_page = 2
                if not next_cursor or total_pages <= 1:
                    self._log(f"[{pool_type}] 共 {total_pages} 页，已全部同步。")
                    return

        for page in range(start_page, total_pages + 1):
            self._state["current_page"] = page
            await asyncio.sleep(interval_sec)

            # Preserve original query params from captured request, overriding pagination fields
            params = {k: v for k, v in context.query_params.items() if k != "uid"}
            params[target_cfg.page_param or "page"] = str(page)
            params[target_cfg.cursor_param or "cursor"] = next_cursor
            params["t"] = str(int(time.time() * 1000))
            resp = None
            for attempt in range(4):
                resp = await async_client.get(base_url, headers=headers, params=params)
                if resp.status_code == 429:
                    wait_s = 1.5 * (attempt + 1)
                    self._log(f"触发限流 (429)，{wait_s:.1f}s 后自动重试第 {page} 页...")
                    await asyncio.sleep(wait_s)
                    continue
                break
            assert resp is not None
            resp.raise_for_status()
            resp_json = resp.json()

            records = parse_api_records(
                resp_json,
                fallback_pool=self._state["current_pool"] or "limited_char",
                fallback_uid=detected_uid,
                mapping=mapping,
                limited_5star_items=self.config.game.limited_5star_items,
                standard_5star_items=self.config.game.standard_5star_items,
                seq_counter=seq_counter,
            )
            if not records:
                self._log(f"第 {page} 页返回为空，拉取完成。")
                break

            pool_type = records[0].pool_type
            self._state["current_pool"] = pool_type
            self._state["last_uid"] = detected_uid
            if pre_existing_ids is None:
                pre_existing_ids = self.repo.get_existing_ids(detected_uid, pool_type)

            min_expected_records = max(0, (total_pages - 1) * 5)
            can_stop_early = len(pre_existing_ids) >= min_expected_records
            all_known = all(r.record_id in pre_existing_ids for r in records)
            ins, skp = self.repo.upsert_records(records)

            self._state["total_fetched"] += len(records)
            self._state["total_inserted"] += ins
            self._state["total_skipped"] += skp

            raw_cursor = extract_by_dot_path(resp_json, mapping.next_cursor_path)
            next_cursor = str(raw_cursor) if raw_cursor is not None else ""

            self._log(
                f"[{pool_type}] 第 {page}/{total_pages} 页：拉取 {len(records)} 条（新增 {ins} / 重复 {skp}）"
            )

            if can_stop_early and all_known and ins == 0:
                self._log(f"[{pool_type}] 已衔接本地最新记录，停止翻页。")
                break
            if not next_cursor:
                self._log(f"[{pool_type}] 已到达末页，拉取完成。")
                break

    async def _fetch_multi_pool_generic(
        self,
        base_url: str,
        headers: dict[str, str],
        context: CapturedContext,
        detected_uid: str,
        interval_sec: float,
        async_client: httpx.AsyncClient,
    ) -> None:
        target_cfg = self.config.proxy.target_api
        mapping = target_cfg.response_mapping

        if context.first_page_response is not None:
            first_pool_code = str(context.query_params.get(target_cfg.pool_param, "1"))
            first_pool: PoolType = normalize_pool_type(
                target_cfg.pool_mapping.get(first_pool_code, first_pool_code)
            )
            first_records = parse_api_records(
                context.first_page_response,
                fallback_pool=first_pool,
                fallback_uid=detected_uid,
                mapping=mapping,
                limited_5star_items=self.config.game.limited_5star_items,
                standard_5star_items=self.config.game.standard_5star_items,
            )
            if first_records:
                detected_uid = first_records[0].uid
                ins, skp = self.repo.upsert_records(first_records)
                self._state["total_fetched"] += len(first_records)
                self._state["total_inserted"] += ins
                self._state["total_skipped"] += skp
                self._state["last_uid"] = detected_uid
                self._log(f"首页响应已解析：UID={detected_uid}，新增 {ins} 条，跳过重复 {skp} 条")

        for api_pool_code, pool_key_raw in target_cfg.pool_mapping.items():
            pool_type = normalize_pool_type(pool_key_raw)
            self._state["current_pool"] = pool_type
            existing_ids = self.repo.get_existing_ids(detected_uid, pool_type)
            cursor_val = "0"

            self._log(f"开始拉取卡池 [{pool_type}] (接口参数 {target_cfg.pool_param}={api_pool_code})")

            for page in range(1, target_cfg.max_pages_per_pool + 1):
                self._state["current_page"] = page
                await asyncio.sleep(interval_sec)

                params = dict(context.query_params)
                params[target_cfg.pool_param] = str(api_pool_code)
                if target_cfg.page_param:
                    params[target_cfg.page_param] = str(page)
                if target_cfg.size_param:
                    params[target_cfg.size_param] = str(target_cfg.page_size)
                if target_cfg.cursor_param and cursor_val and cursor_val != "0":
                    params[target_cfg.cursor_param] = cursor_val

                method = (context.method or target_cfg.method or "GET").upper()
                resp = None
                for attempt in range(4):
                    if method == "POST":
                        body_payload = dict(context.body) if isinstance(context.body, dict) else {}
                        body_payload[target_cfg.pool_param] = api_pool_code
                        if target_cfg.page_param:
                            body_payload[target_cfg.page_param] = page
                        if target_cfg.size_param:
                            body_payload[target_cfg.size_param] = target_cfg.page_size
                        if target_cfg.cursor_param and cursor_val and cursor_val != "0":
                            body_payload[target_cfg.cursor_param] = cursor_val
                        resp = await async_client.post(base_url, headers=headers, params=params, json=body_payload)
                    else:
                        resp = await async_client.get(base_url, headers=headers, params=params)
                    if resp.status_code == 429:
                        wait_s = 1.5 * (attempt + 1)
                        self._log(f"触发限流 (429)，{wait_s:.1f}s 后自动重试卡池 [{pool_type}] 第 {page} 页...")
                        await asyncio.sleep(wait_s)
                        continue
                    break
                assert resp is not None
                resp.raise_for_status()
                resp_json = resp.json()

                records = parse_api_records(
                    resp_json,
                    fallback_pool=pool_type,
                    fallback_uid=detected_uid,
                    mapping=mapping,
                    limited_5star_items=self.config.game.limited_5star_items,
                    standard_5star_items=self.config.game.standard_5star_items,
                )

                if not records:
                    self._log(f"卡池 [{pool_type}] 第 {page} 页为空，拉取完成。")
                    break

                detected_uid = records[0].uid
                self._state["last_uid"] = detected_uid

                all_known = all(r.record_id in existing_ids for r in records)
                ins, skp = self.repo.upsert_records(records)
                for r in records:
                    existing_ids.add(r.record_id)

                self._state["total_fetched"] += len(records)
                self._state["total_inserted"] += ins
                self._state["total_skipped"] += skp
                cursor_val = records[-1].record_id

                self._log(
                    f"卡池 [{pool_type}] 第 {page} 页：拉取 {len(records)} 条（新增 {ins} / 重复 {skp}）"
                )

                if all_known and ins == 0:
                    self._log(f"卡池 [{pool_type}] 已衔接本地最新记录，停止翻页。")
                    break
