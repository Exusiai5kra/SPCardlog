from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from app.config import CERTS_DIR, AppConfig
from app.models import CapturedContext, CapturedSample
from app.sys_proxy import WindowsSystemProxyManager

logger = logging.getLogger("spcardlog.proxy")

SENSITIVE_PARAM_KEYWORDS = (
    "auth",
    "token",
    "ticket",
    "sign",
    "cookie",
    "session",
    "secret",
    "key",
    "udid",
)


def _is_host_allowed(host: str, allowed_hosts: list[str]) -> bool:
    if not allowed_hosts:
        return True
    lower_host = host.lower().split(":")[0]
    return any(
        lower_host == d.lower() or lower_host.endswith("." + d.lower())
        for d in allowed_hosts
        if d
    )


def _sanitize_query_params(params: dict[str, str]) -> dict[str, str]:
    sanitized: dict[str, str] = {}
    for k, v in params.items():
        kl = k.lower()
        if any(s in kl for s in SENSITIVE_PARAM_KEYWORDS):
            sanitized[k] = "***"
        else:
            sanitized[k] = v
    return sanitized


def _sanitize_url(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.query:
        return url
    safe_qs = _sanitize_query_params(dict(parse_qsl(parsed.query, keep_blank_values=True)))
    return urlunparse(
        (parsed.scheme, parsed.netloc, parsed.path, parsed.params, urlencode(safe_qs), parsed.fragment)
    )


def _truncate_json_sample(data: Any, max_list_items: int = 2, max_depth: int = 4) -> Any:
    """Create a compact structural preview of a JSON payload for logs/captured_samples.json."""
    if max_depth <= 0:
        return "..."
    if isinstance(data, dict):
        return {
            str(k): _truncate_json_sample(v, max_list_items=max_list_items, max_depth=max_depth - 1)
            for k, v in list(data.items())[:25]
        }
    if isinstance(data, list):
        preview = [
            _truncate_json_sample(item, max_list_items=max_list_items, max_depth=max_depth - 1)
            for item in data[:max_list_items]
        ]
        if len(data) > max_list_items:
            preview.append(f"... ({len(data)} items total)")
        return preview
    if isinstance(data, str) and len(data) > 160:
        return data[:160] + "..."
    return data


def _match_keywords_and_regex(
    url: str, keywords: list[str], regexes: list[str]
) -> list[str]:
    matched: list[str] = []
    lower_url = url.lower()
    for kw in keywords:
        if kw and kw.lower() in lower_url:
            matched.append(kw)
    for pattern in regexes:
        if not pattern:
            continue
        try:
            if re.search(pattern, url, re.IGNORECASE):
                matched.append(f"re:{pattern}")
        except re.error:
            continue
    return matched


def _matches_target_pattern(url: str, pattern: str) -> bool:
    if not pattern:
        return False
    if pattern.startswith("re:"):
        try:
            return re.search(pattern[3:], url, re.IGNORECASE) is not None
        except re.error:
            return False
    return pattern.lower() in url.lower()


class SilverPalaceAddon:
    """mitmproxy Addon for Silver Palace traffic sniffing and first-page gacha capture."""

    def __init__(
        self,
        config: AppConfig,
        samples_sink: Callable[[CapturedSample], None],
        on_target_captured: Callable[[CapturedContext], None],
        request_shutdown: Callable[[], None],
    ) -> None:
        self.config = config
        self.samples_sink = samples_sink
        self.on_target_captured = on_target_captured
        self.request_shutdown = request_shutdown
        self._seen_tokens: set[str] = set()
        self._latest_role_id: str | None = None

    def request(self, flow: Any) -> None:
        try:
            url = flow.request.pretty_url
            if "/gacha/redirect" in url:
                qs = dict(parse_qsl(urlparse(url).query, keep_blank_values=True))
                if qs.get("role_id"):
                    self._latest_role_id = qs["role_id"]
        except Exception:
            pass

    def tls_failed_client(self, data: Any) -> None:
        try:
            sni = getattr(data.context.client, "sni", None) or str(getattr(data.context.server, "address", "unknown"))
            logger.warning("[TLS FAILED] 客户端拒绝了 mitmproxy 证书 (SNI=%s): %s", sni, getattr(data, "error", ""))
        except Exception:
            pass

    def response(self, flow: Any) -> None:
        try:
            if flow.response is None:
                return

            content_type = flow.response.headers.get("content-type", "").lower()
            raw_text = flow.response.get_text(strict=False) or ""
            is_json_ct = "json" in content_type or raw_text.lstrip().startswith(("{", "["))
            if not is_json_ct:
                return

            try:
                resp_json = json.loads(raw_text)
            except Exception:
                return

            url = flow.request.pretty_url
            parsed = urlparse(url)
            query_params = dict(parse_qsl(parsed.query, keep_blank_values=True))
            method = flow.request.method.upper()
            header_keys = sorted(list(flow.request.headers.keys()))

            req_body: Any = None
            req_text = flow.request.get_text(strict=False)
            if req_text:
                try:
                    req_body = json.loads(req_text)
                except Exception:
                    req_body = req_text[:300]

            proxy_cfg = self.config.proxy
            matched = _match_keywords_and_regex(
                url, proxy_cfg.url_keywords, proxy_cfg.url_regexes
            )

            # 1) Sniffer mode: only log whitelisted game domains, with query params & headers sanitized
            if proxy_cfg.sniffer_mode and _is_host_allowed(parsed.netloc, proxy_cfg.allowed_hosts):
                safe_params = _sanitize_query_params(query_params)
                safe_url = _sanitize_url(url)
                sample = CapturedSample(
                    id=uuid.uuid4().hex[:12],
                    timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    method=method,
                    url=safe_url,
                    host=parsed.netloc,
                    path=parsed.path,
                    query_params=safe_params,
                    header_keys=header_keys,
                    request_body_preview=_truncate_json_sample(req_body) if req_body is not None else None,
                    response_status=flow.response.status_code,
                    response_sample=_truncate_json_sample(resp_json),
                    matched_keywords=matched,
                )
                self.samples_sink(sample)
                logger.info(
                    "[SNIFFER] %s %s (status=%s, matched=%s, headers=%d)",
                    method,
                    safe_url,
                    flow.response.status_code,
                    matched,
                    len(header_keys),
                )

            # 2) Target API interception: capture page 1 context & hand off to async fetcher
            target_pattern = proxy_cfg.target_api.url_pattern.strip()
            if target_pattern and _matches_target_pattern(url, target_pattern):
                full_headers = {k: v for k, v in flow.request.headers.items()}
                auth_sig = (
                    full_headers.get("Authorization")
                    or full_headers.get("authorization")
                    or f"{parsed.netloc}{parsed.path}:{query_params.get('pool_type', '')}"
                )
                if auth_sig not in self._seen_tokens:
                    self._seen_tokens.add(auth_sig)
                    if self._latest_role_id and "uid" not in query_params:
                        query_params["uid"] = self._latest_role_id
                    context = CapturedContext(
                        url=url,
                        method=method,
                        headers=full_headers,
                        query_params=query_params,
                        body=req_body,
                        first_page_response=resp_json,
                        captured_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    )
                    logger.info(
                        "[TARGET CAPTURED] %s %s -> handing off to async fetcher (auto_stop=%s)",
                        method,
                        url,
                        proxy_cfg.auto_stop_on_capture,
                    )
                    self.on_target_captured(context)
                    if proxy_cfg.auto_stop_on_capture:
                        self.request_shutdown()
        except Exception as exc:
            logger.exception("Error inside SilverPalaceAddon.response: %s", exc)


class ProxyManager:
    """Manages mitmproxy DumpMaster lifecycle in a background thread."""

    def __init__(
        self,
        config: AppConfig,
        on_target_captured: Callable[[CapturedContext], None] | None = None,
    ) -> None:
        self.config = config
        self.on_target_captured = on_target_captured
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._master: Any = None
        self._state: str = "idle"  # idle | starting | running | captured | error
        self._last_error: str | None = None
        self._active_mode: str = ""
        self._samples: list[CapturedSample] = []
        self._sys_proxy = WindowsSystemProxyManager()
        self._load_existing_samples()

    @property
    def samples_path(self) -> Path:
        return self.config.resolve_path(self.config.proxy.samples_path)

    def _load_existing_samples(self) -> None:
        path = self.samples_path
        if not path.exists():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                self._samples = [CapturedSample.model_validate(item) for item in raw]
        except Exception:
            self._samples = []

    def _persist_samples(self) -> None:
        path = self.samples_path
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = [s.model_dump(mode="json") for s in self._samples]
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def add_sample(self, sample: CapturedSample) -> None:
        with self._lock:
            self._samples.insert(0, sample)
            max_items = max(10, self.config.proxy.max_samples)
            if len(self._samples) > max_items:
                self._samples = self._samples[:max_items]
            try:
                self._persist_samples()
            except Exception as exc:
                logger.warning("Failed to persist captured samples: %s", exc)

    def get_samples(self, only_matched: bool = False) -> list[CapturedSample]:
        with self._lock:
            if only_matched:
                return [s for s in self._samples if s.matched_keywords]
            return list(self._samples)

    def clear_samples(self) -> None:
        with self._lock:
            self._samples = []
            self._persist_samples()

    def update_config(self, config: AppConfig) -> None:
        with self._lock:
            self.config = config

    def status(self) -> dict[str, Any]:
        with self._lock:
            proxy_cfg = self.config.proxy
            return {
                "state": self._state,
                "active_mode": self._active_mode,
                "configured_mode": proxy_cfg.mode,
                "auto_system_proxy": proxy_cfg.auto_system_proxy,
                "system_proxy_active": self._sys_proxy.is_active,
                "process_name": proxy_cfg.process_name,
                "fallback_address": f"{proxy_cfg.fallback_host}:{proxy_cfg.fallback_port}",
                "sniffer_mode": proxy_cfg.sniffer_mode,
                "target_url_pattern": proxy_cfg.target_api.url_pattern,
                "sample_count": len(self._samples),
                "last_error": self._last_error,
            }

    def start(self, mode_override: str | None = None) -> dict[str, Any]:
        with self._lock:
            if self._master is not None or self._state in ("starting", "running"):
                return self.status()
            self._state = "starting"
            self._last_error = None

        mode = mode_override or self.config.proxy.mode
        self._thread = threading.Thread(
            target=self._run_master_thread,
            args=(mode,),
            name="mitmproxy-master",
            daemon=True,
        )
        self._thread.start()
        return self.status()

    def _run_master_thread(self, mode: str) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._run_master_async(mode))
        except Exception as exc:
            logger.exception("mitmproxy thread exited with error: %s", exc)
            with self._lock:
                self._state = "error"
                self._last_error = str(exc)
        finally:
            try:
                loop.close()
            except Exception:
                pass
            self._loop = None
            self._master = None

    async def _run_master_async(self, mode: str) -> None:
        from mitmproxy import options
        from mitmproxy.tools.dump import DumpMaster

        CERTS_DIR.mkdir(parents=True, exist_ok=True)
        proxy_cfg = self.config.proxy
        if mode == "local":
            mitm_mode = f"local:{proxy_cfg.process_name}"
            opts = options.Options(mode=[mitm_mode], confdir=str(CERTS_DIR))
            active_desc = f"进程级透明拦截 ({mitm_mode})"
        else:
            opts = options.Options(
                listen_host=proxy_cfg.fallback_host,
                listen_port=proxy_cfg.fallback_port,
                mode=["regular"],
                confdir=str(CERTS_DIR),
            )
            if proxy_cfg.auto_system_proxy:
                self._sys_proxy.enable(proxy_cfg.fallback_host, proxy_cfg.fallback_port)
                active_desc = f"本地 HTTP 代理 + 自动系统代理 ({proxy_cfg.fallback_host}:{proxy_cfg.fallback_port} · 兼容 TUN)"
            else:
                active_desc = f"本地 HTTP 代理 ({proxy_cfg.fallback_host}:{proxy_cfg.fallback_port})"

        master = DumpMaster(opts, with_termlog=False, with_dumper=False)
        self._master = master

        def _handle_captured(ctx: CapturedContext) -> None:
            if self.config.proxy.auto_stop_on_capture:
                with self._lock:
                    self._state = "captured"
            if self.on_target_captured:
                self.on_target_captured(ctx)

        def _request_shutdown() -> None:
            if self._master is not None:
                self._master.shutdown()

        addon = SilverPalaceAddon(
            config=self.config,
            samples_sink=self.add_sample,
            on_target_captured=_handle_captured,
            request_shutdown=_request_shutdown,
        )
        master.addons.add(addon)

        with self._lock:
            self._state = "running"
            self._active_mode = active_desc

        try:
            await master.run()
        finally:
            self._sys_proxy.restore()
            with self._lock:
                if self._state != "captured":
                    self._state = "idle"
                self._active_mode = ""

    def stop(self) -> dict[str, Any]:
        self._sys_proxy.restore()
        master = self._master
        loop = self._loop
        if master is not None and loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(master.shutdown)
            except Exception as exc:
                logger.warning("Error shutting down mitmproxy: %s", exc)
        with self._lock:
            if self._state in ("starting", "running"):
                self._state = "idle"
            self._active_mode = ""
        return self.status()
