from __future__ import annotations

import json
import sqlite3
import time
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from app.models import (
    GachaRecord,
    PoolType,
    UIGFExport,
    UIGFInfo,
    normalize_pool_type,
)


def generate_deterministic_id(
    uid: str,
    pool_type: str,
    gacha_time: str,
    seq_in_second: int,
) -> str:
    """Generate a deterministic primary key when the game API omits unique record IDs."""
    return f"{uid}_{pool_type}_{gacha_time}_{seq_in_second}"


def assign_deterministic_ids(
    raw_items: list[dict[str, Any]],
    seq_counter: dict[tuple[str, str, str], int] | None = None,
) -> list[GachaRecord]:
    """Convert raw dict items into GachaRecord objects, generating deterministic IDs if missing.

    Pass a shared `seq_counter` across pages of the same pool fetch so 10-pulls
    spanning two 5-item pages with identical timestamps get unique seq numbers (0..9).
    """
    counter: dict[tuple[str, str, str], int] = (
        seq_counter if seq_counter is not None else defaultdict(int)
    )
    records: list[GachaRecord] = []

    for item in raw_items:
        uid = str(item.get("uid", "unknown")).strip() or "unknown"
        pool_type = normalize_pool_type(str(item.get("pool_type", "limited_char")))
        gacha_time = str(item.get("gacha_time", "")).strip()
        raw_id = str(item.get("record_id") or "").strip()

        if not raw_id:
            key = (uid, pool_type, gacha_time)
            seq = counter[key]
            counter[key] = seq + 1
            record_id = generate_deterministic_id(uid, pool_type, gacha_time, seq)
        else:
            record_id = raw_id

        raw_json_val = item.get("raw_json")
        if isinstance(raw_json_val, str):
            raw_json = raw_json_val
        else:
            raw_json = json.dumps(raw_json_val if raw_json_val is not None else item, ensure_ascii=False)

        records.append(
            GachaRecord(
                uid=uid,
                record_id=record_id,
                pool_type=pool_type,
                item_name=str(item.get("item_name", "未知物品")),
                item_type=str(item.get("item_type", "角色")),
                rarity=int(item.get("rarity", 3)),
                is_up=bool(item.get("is_up", False)),
                gacha_time=gacha_time,
                raw_json=raw_json,
            )
        )

    return records


class GachaRepository:
    """SQLite repository for Silver Palace gacha records with incremental deduplication."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS gacha_records (
                    record_id TEXT PRIMARY KEY,
                    uid TEXT NOT NULL,
                    pool_type TEXT NOT NULL,
                    item_name TEXT NOT NULL,
                    item_type TEXT NOT NULL,
                    rarity INTEGER NOT NULL,
                    is_up INTEGER NOT NULL DEFAULT 0,
                    gacha_time TEXT NOT NULL,
                    raw_json TEXT NOT NULL DEFAULT '{}'
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_gacha_uid_pool_time
                ON gacha_records (uid, pool_type, gacha_time, record_id)
                """
            )

    def upsert_records(self, records: Iterable[GachaRecord]) -> tuple[int, int]:
        """Insert records incrementally without overwriting existing history.

        Returns (inserted_count, skipped_count).
        """
        rows = [
            (
                r.record_id,
                r.uid,
                r.pool_type,
                r.item_name,
                r.item_type,
                r.rarity,
                1 if r.is_up else 0,
                r.gacha_time,
                r.raw_json,
            )
            for r in records
        ]
        if not rows:
            return (0, 0)

        inserted = 0
        with self._connect() as conn:
            before = conn.total_changes
            conn.executemany(
                """
                INSERT OR IGNORE INTO gacha_records (
                    record_id, uid, pool_type, item_name, item_type,
                    rarity, is_up, gacha_time, raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            inserted = conn.total_changes - before

        skipped = len(rows) - inserted
        return (inserted, skipped)

    def get_records(
        self,
        uid: str | None = None,
        pool_type: PoolType | None = None,
        limit: int | None = None,
        offset: int = 0,
        descending: bool = False,
    ) -> list[GachaRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if uid:
            clauses.append("uid = ?")
            params.append(uid)
        if pool_type:
            clauses.append("pool_type = ?")
            params.append(pool_type)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order = "DESC" if descending else "ASC"
        sql = f"""
            SELECT record_id, uid, pool_type, item_name, item_type,
                   rarity, is_up, gacha_time, raw_json
            FROM gacha_records
            {where}
            ORDER BY gacha_time {order}, record_id {order}
        """
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params.extend([limit, offset])

        with self._connect() as conn:
            cursor = conn.execute(sql, params)
            rows = cursor.fetchall()

        return [
            GachaRecord(
                record_id=row["record_id"],
                uid=row["uid"],
                pool_type=row["pool_type"],
                item_name=row["item_name"],
                item_type=row["item_type"],
                rarity=int(row["rarity"]),
                is_up=bool(row["is_up"]),
                gacha_time=row["gacha_time"],
                raw_json=row["raw_json"],
            )
            for row in rows
        ]

    def count_records(self, uid: str | None = None, pool_type: PoolType | None = None) -> int:
        clauses: list[str] = []
        params: list[Any] = []
        if uid:
            clauses.append("uid = ?")
            params.append(uid)
        if pool_type:
            clauses.append("pool_type = ?")
            params.append(pool_type)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            row = conn.execute(f"SELECT COUNT(*) AS cnt FROM gacha_records {where}", params).fetchone()
            return int(row["cnt"]) if row else 0

    def record_exists(self, record_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM gacha_records WHERE record_id = ? LIMIT 1",
                (record_id,),
            ).fetchone()
            return row is not None

    def get_existing_ids(self, uid: str, pool_type: PoolType) -> set[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT record_id FROM gacha_records WHERE uid = ? AND pool_type = ?",
                (uid, pool_type),
            ).fetchall()
            return {row["record_id"] for row in rows}

    def list_uids(self) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT uid FROM gacha_records ORDER BY uid ASC"
            ).fetchall()
            return [row["uid"] for row in rows]

    def delete_uid(self, uid: str) -> int:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM gacha_records WHERE uid = ?", (uid,))
            return cursor.rowcount

    def export_uigf(self, uid: str) -> UIGFExport:
        records = self.get_records(uid=uid)
        return UIGFExport(
            info=UIGFInfo(export_timestamp=int(time.time())),
            uid=uid,
            list=records,
        )

    def export_all_uigf(self) -> dict[str, Any]:
        """Export ALL accounts into a single multi-account UIGF v4 backup JSON."""
        uids = self.list_uids()
        profiles = []
        all_records: list[dict[str, Any]] = []
        for u in uids:
            recs = [r.model_dump(mode="json") for r in self.get_records(uid=u)]
            profiles.append({"uid": u, "list": recs})
            all_records.extend(recs)
        return {
            "info": UIGFInfo(export_timestamp=int(time.time())).model_dump(mode="json"),
            "uid": uids[0] if uids else "",
            "profiles": profiles,
            "list": all_records,
        }

    def import_uigf(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Import single-account or multi-account UIGF JSON backup with incremental deduplication."""
        normalized_items: list[dict[str, Any]] = []

        profiles = payload.get("profiles")
        if isinstance(profiles, list) and profiles:
            for prof in profiles:
                if not isinstance(prof, dict):
                    continue
                prof_uid = str(prof.get("uid") or "imported")
                prof_list = prof.get("list")
                if not isinstance(prof_list, list):
                    continue
                for entry in prof_list:
                    if not isinstance(entry, dict):
                        continue
                    item = dict(entry)
                    item.setdefault("uid", prof_uid)
                    normalized_items.append(item)
        else:
            raw_list = payload.get("list")
            if not isinstance(raw_list, list):
                raise ValueError("Invalid UIGF JSON: missing 'list' or 'profiles' array")

            default_uid = str(payload.get("uid") or payload.get("info", {}).get("uid") or "imported")
            for entry in raw_list:
                if not isinstance(entry, dict):
                    continue
                item = dict(entry)
                item.setdefault("uid", default_uid)
                normalized_items.append(item)

        records = assign_deterministic_ids(normalized_items)
        inserted, skipped = self.upsert_records(records)
        uids = sorted({r.uid for r in records})
        return {
            "total": len(records),
            "inserted": inserted,
            "skipped": skipped,
            "uids": uids,
        }
