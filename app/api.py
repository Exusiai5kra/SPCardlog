from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.analyzer import analyze_all_pools
from app.cert_helper import check_windows_cert_status, install_windows_cert, uninstall_windows_cert
from app.config import BASE_DIR, AppConfig, load_config, save_config
from app.database import GachaRepository
from app.fetcher import GachaFetcher
from app.mock_data import DEMO_UID, generate_mock_records
from app.models import CapturedContext, PoolType
from app.proxy_addon import ProxyManager

logger = logging.getLogger("spcardlog.api")


class ProxyStartRequest(BaseModel):
    mode: str | None = None
    process_name: str | None = None
    sniffer_mode: bool | None = None


class SelectTargetRequest(BaseModel):
    url_pattern: str
    method: str = "GET"
    pool_param: str | None = None
    page_param: str | None = None
    size_param: str | None = None
    cursor_param: str | None = None
    list_path: str | None = None


class ProxyConfigPatch(BaseModel):
    mode: str | None = None
    process_name: str | None = None
    fallback_port: int | None = None
    sniffer_mode: bool | None = None
    url_keywords: list[str] | None = None
    url_regexes: list[str] | None = None
    target_url_pattern: str | None = None


def create_app(config: AppConfig | None = None, db_path: str | Path | None = None) -> FastAPI:
    cfg = config or load_config()
    resolved_db = Path(db_path) if db_path is not None else cfg.resolve_path(cfg.server.db_path)
    repo = GachaRepository(resolved_db)
    fetcher = GachaFetcher(cfg, repo)

    main_loop: asyncio.AbstractEventLoop | None = None

    def _on_target_captured(ctx: CapturedContext) -> None:
        if main_loop is not None and main_loop.is_running():
            asyncio.run_coroutine_threadsafe(fetcher.fetch_all_pools(ctx), main_loop)
        else:
            logger.warning("Main event loop unavailable; cannot schedule background fetch.")

    proxy_manager = ProxyManager(cfg, on_target_captured=_on_target_captured)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        nonlocal main_loop
        main_loop = asyncio.get_running_loop()
        cert = check_windows_cert_status()
        if not cert["installed"]:
            logger.warning(
                "未检测到 mitmproxy 根证书！若需拦截 HTTPS 流量，请在终端运行：%s",
                cert["install_command"],
            )
        yield
        logger.info("正在退出：自动停止代理、还原系统代理并静默卸载临时证书...")
        proxy_manager.stop()
        try:
            uninstall_windows_cert()
        except Exception as exc:
            logger.warning("退出时卸载证书出现异常：%s", exc)

    app = FastAPI(
        title="SPCardlog - 《白银之城》破幕记录拦截与统计工具",
        version="0.1.0",
        lifespan=lifespan,
    )

    static_dir = BASE_DIR / "static"
    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        index_file = static_dir / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=404, detail="static/index.html not found")
        return FileResponse(str(index_file))

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "app": "SPCardlog",
            "version": "0.1.0",
            "uids": repo.list_uids(),
            "cert": check_windows_cert_status(),
        }

    @app.get("/api/cert/status")
    async def cert_status() -> dict[str, Any]:
        return check_windows_cert_status()

    @app.post("/api/cert/install")
    async def cert_install() -> dict[str, Any]:
        return await asyncio.to_thread(install_windows_cert)

    @app.post("/api/cert/uninstall")
    async def cert_uninstall() -> dict[str, Any]:
        return await asyncio.to_thread(uninstall_windows_cert)

    @app.get("/api/uids")
    async def list_uids() -> dict[str, Any]:
        return {"uids": repo.list_uids()}

    @app.get("/api/analysis")
    async def get_analysis(uid: str | None = Query(default=None)) -> dict[str, Any]:
        uids = repo.list_uids()
        active_uid = uid or (uids[0] if uids else "")
        records = repo.get_records(uid=active_uid) if active_uid else []
        analysis = analyze_all_pools(active_uid or "未选择", records)
        return {
            "active_uid": active_uid,
            "uids": uids,
            "analysis": analysis.model_dump(mode="json"),
        }

    @app.get("/api/records")
    async def get_records(
        uid: str | None = Query(default=None),
        pool_type: PoolType | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        uids = repo.list_uids()
        active_uid = uid or (uids[0] if uids else None)
        if not active_uid:
            return {"uid": "", "total": 0, "items": []}
        items = repo.get_records(
            uid=active_uid,
            pool_type=pool_type,
            limit=limit,
            offset=offset,
            descending=True,
        )
        total = repo.count_records(uid=active_uid, pool_type=pool_type)
        return {
            "uid": active_uid,
            "total": total,
            "items": [r.model_dump(mode="json") for r in items],
        }

    @app.post("/api/mock/load")
    async def load_mock_data(uid: str = Query(default=DEMO_UID)) -> dict[str, Any]:
        records = generate_mock_records(uid=uid)
        inserted, skipped = repo.upsert_records(records)
        return {
            "uid": uid,
            "total_generated": len(records),
            "inserted": inserted,
            "skipped": skipped,
            "message": f"已加载《白银之城》模拟破幕数据（UID: {uid}），新增 {inserted} 条，去重跳过 {skipped} 条。",
        }

    @app.delete("/api/uids/{uid}")
    async def delete_uid(uid: str) -> dict[str, Any]:
        deleted = repo.delete_uid(uid)
        return {"uid": uid, "deleted": deleted}

    @app.get("/api/export/uigf")
    async def export_uigf(
        uid: str | None = Query(default=None),
        all_accounts: bool = Query(default=False),
    ) -> JSONResponse:
        uids = repo.list_uids()
        if not uids:
            raise HTTPException(status_code=404, detail="没有可导出的记录")
        if all_accounts:
            payload = repo.export_all_uigf()
            return JSONResponse(
                content=payload,
                headers={
                    "Content-Disposition": 'attachment; filename="silverpalace_all_accounts_backup.json"'
                },
            )
        active_uid = uid or uids[0]
        exported = repo.export_uigf(active_uid)
        return JSONResponse(
            content=exported.model_dump(mode="json"),
            headers={
                "Content-Disposition": f'attachment; filename="silverpalace_uigf_{active_uid}.json"'
            },
        )

    @app.post("/api/import/uigf")
    async def import_uigf(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            result = repo.import_uigf(payload)
            return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/proxy/status")
    async def proxy_status() -> dict[str, Any]:
        return {
            "proxy": proxy_manager.status(),
            "fetcher": fetcher.status(),
            "cert": check_windows_cert_status(),
        }

    @app.post("/api/proxy/start")
    async def proxy_start(req: ProxyStartRequest | None = None) -> dict[str, Any]:
        nonlocal cfg
        changed = False
        if req is not None:
            if req.mode in ("local", "regular"):
                cfg.proxy.mode = req.mode
                changed = True
            if req.process_name is not None and req.process_name.strip():
                cfg.proxy.process_name = req.process_name.strip()
                changed = True
            if req.sniffer_mode is not None:
                cfg.proxy.sniffer_mode = req.sniffer_mode
                changed = True
        if changed:
            save_config(cfg)
            proxy_manager.update_config(cfg)
        return {"proxy": proxy_manager.start(mode_override=cfg.proxy.mode)}

    @app.post("/api/proxy/stop")
    async def proxy_stop() -> dict[str, Any]:
        return {"proxy": proxy_manager.stop()}

    @app.get("/api/proxy/samples")
    async def proxy_samples(only_matched: bool = Query(default=False)) -> dict[str, Any]:
        samples = proxy_manager.get_samples(only_matched=only_matched)
        return {
            "count": len(samples),
            "samples": [s.model_dump(mode="json") for s in samples],
        }

    @app.delete("/api/proxy/samples")
    async def proxy_clear_samples() -> dict[str, Any]:
        proxy_manager.clear_samples()
        return {"status": "cleared"}

    @app.post("/api/proxy/select-target")
    async def select_target_api(req: SelectTargetRequest) -> dict[str, Any]:
        nonlocal cfg
        cfg.proxy.target_api.url_pattern = req.url_pattern.strip()
        cfg.proxy.target_api.method = req.method.upper()
        if req.pool_param:
            cfg.proxy.target_api.pool_param = req.pool_param.strip()
        if req.page_param:
            cfg.proxy.target_api.page_param = req.page_param.strip()
        if req.size_param:
            cfg.proxy.target_api.size_param = req.size_param.strip()
        if req.cursor_param:
            cfg.proxy.target_api.cursor_param = req.cursor_param.strip()
        if req.list_path:
            cfg.proxy.target_api.response_mapping.list_path = req.list_path.strip()
        save_config(cfg)
        proxy_manager.update_config(cfg)
        return {
            "status": "updated",
            "target_api": cfg.proxy.target_api.model_dump(mode="json"),
        }

    @app.get("/api/config")
    async def get_config() -> dict[str, Any]:
        return cfg.model_dump(mode="json")

    @app.put("/api/config")
    async def patch_config(patch: ProxyConfigPatch) -> dict[str, Any]:
        nonlocal cfg
        if patch.mode in ("local", "regular"):
            cfg.proxy.mode = patch.mode
        if patch.process_name is not None and patch.process_name.strip():
            cfg.proxy.process_name = patch.process_name.strip()
        if patch.fallback_port is not None and 1024 <= patch.fallback_port <= 65535:
            cfg.proxy.fallback_port = patch.fallback_port
        if patch.sniffer_mode is not None:
            cfg.proxy.sniffer_mode = patch.sniffer_mode
        if patch.url_keywords is not None:
            cfg.proxy.url_keywords = [k.strip() for k in patch.url_keywords if k.strip()]
        if patch.url_regexes is not None:
            cfg.proxy.url_regexes = [r.strip() for r in patch.url_regexes if r.strip()]
        if patch.target_url_pattern is not None:
            cfg.proxy.target_api.url_pattern = patch.target_url_pattern.strip()
        save_config(cfg)
        proxy_manager.update_config(cfg)
        return cfg.model_dump(mode="json")

    @app.get("/api/fetcher/status")
    async def fetcher_status() -> dict[str, Any]:
        return fetcher.status()

    return app


app = create_app()
