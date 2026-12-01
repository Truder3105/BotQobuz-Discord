"""
Extractor asíncrono de audio desde YouTube mediante `yt-dlp` para `/play`.

Incluye un proveedor EJS en memoria basado en `quickjs-ng` (~3 MB RAM, libera el GIL
de Python) y caché persistente en disco (`data/yt_player_cache.json`) para resolver
los desafíos JS (`n` y `sig`) de YouTube en milisegundos incluso en contenedores
gratuitos con 256 MB de RAM y 0.15 CPU (como `bot-hosting.net`).
"""

from __future__ import annotations

import asyncio
import collections
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import yt_dlp

from bot.config import DATA_DIR

logger = logging.getLogger(__name__)

_URL_RE = re.compile(r"^https?://", re.IGNORECASE)
_PLAYER_CACHE_FILE = DATA_DIR / "yt_player_cache.json"
_CACHE_LOCK = threading.Lock()
_MEM_PLAYER_CACHE: dict[str, str] = {}
_CACHE_LOADED = False

_YDL_BASE_OPTS: dict[str, Any] = {
    "format": "bestaudio/best",
    "noplaylist": True,
    "quiet": True,
    "no_warnings": True,
    "default_search": "ytsearch1",
    "source_address": "0.0.0.0",
    "extract_flat": False,
    "socket_timeout": 15,
    "retries": 2,
}


class YouTubeAuthRequiredError(RuntimeError):
    """YouTube bloqueó la consulta anónima desde la IP del servidor (anti-bot o edad)."""


def _load_player_cache_from_disk() -> None:
    global _CACHE_LOADED
    if _CACHE_LOADED:
        return
    _CACHE_LOADED = True
    if not _PLAYER_CACHE_FILE.is_file():
        return
    try:
        raw = json.loads(_PLAYER_CACHE_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for k, v in raw.items():
                if isinstance(k, str) and isinstance(v, str) and v:
                    _MEM_PLAYER_CACHE[k] = v
    except Exception as exc:
        logger.debug("No se pudo leer caché de player YouTube (%s): %s", _PLAYER_CACHE_FILE, exc)


def _save_player_cache_to_disk() -> None:
    try:
        # Conservar únicamente las últimas 3 versiones del player (~45 KB en total)
        while len(_MEM_PLAYER_CACHE) > 3:
            oldest_key = next(iter(_MEM_PLAYER_CACHE))
            _MEM_PLAYER_CACHE.pop(oldest_key, None)
        _PLAYER_CACHE_FILE.write_text(
            json.dumps(_MEM_PLAYER_CACHE, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception as exc:
        logger.debug("No se pudo guardar caché de player YouTube: %s", exc)


def register_quickjs_ejs_provider() -> bool:
    """
    Registra un proveedor EJS ligero en memoria usando `quickjs-ng` + `yt-dlp-ejs`.

    Evita invocar `deno` (V8 consume >120 MB de RAM y falla en contenedores de 256 MB)
    y guarda el `preprocessed_player` en `data/yt_player_cache.json` para acelerar x20
    las búsquedas posteriores en CPUs compartidas.
    """
    try:
        import quickjs  # type: ignore[import-not-found]
        from yt_dlp.dependencies import yt_dlp_ejs as has_ejs
        from yt_dlp.extractor.youtube.jsc._builtin.ejs import EJSBaseJCP
        from yt_dlp.extractor.youtube.jsc.provider import (
            JsChallengeProvider,
            JsChallengeProviderError,
            JsChallengeProviderResponse,
            JsChallengeRequest,
            JsChallengeResponse,
            JsChallengeType,
            NChallengeOutput,
            SigChallengeOutput,
            register_preference,
            register_provider,
        )
        from yt_dlp.extractor.youtube.pot._provider import BuiltinIEContentProvider
    except Exception as exc:
        logger.debug("Proveedor quickjs-ng EJS no disponible: %s", exc)
        return False

    if not has_ejs:
        return False

    if getattr(register_quickjs_ejs_provider, "_registered", False):
        return True

    @register_provider
    class InProcessQuickJSJCP(EJSBaseJCP, BuiltinIEContentProvider):
        PROVIDER_NAME = "pyquickjs"
        JS_RUNTIME_NAME = "pyquickjs"

        def is_available(self) -> bool:
            return self._available

        def _real_bulk_solve(self, requests: list[JsChallengeRequest]):
            with _CACHE_LOCK:
                _load_player_cache_from_disk()

            grouped: dict[str, list[JsChallengeRequest]] = collections.defaultdict(list)
            for req in requests:
                grouped[req.input.player_url].append(req)

            for player_url, grouped_requests in grouped.items():
                cache_key = f"{self._SCRIPT_VERSION}:{player_url}"
                with _CACHE_LOCK:
                    preprocessed = _MEM_PLAYER_CACHE.get(cache_key)

                if preprocessed:
                    cached = True
                    player = preprocessed
                else:
                    cached = False
                    video_id = next((r.video_id for r in grouped_requests), None)
                    player = self._get_player(video_id, player_url)

                t0 = time.perf_counter()
                stdin = self._construct_stdin(player, cached, grouped_requests)
                stdout = self._run_js_runtime(stdin)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                logger.info(
                    "Desafío JS de YouTube resuelto con quickjs-ng (cached=%s) en %.0f ms",
                    cached,
                    elapsed_ms,
                )

                output = json.loads(stdout)
                if output.get("type") == "error":
                    raise JsChallengeProviderError(str(output.get("error", "EJS error")))

                new_preprocessed = output.get("preprocessed_player")
                if not cached and isinstance(new_preprocessed, str) and new_preprocessed:
                    with _CACHE_LOCK:
                        _MEM_PLAYER_CACHE[cache_key] = new_preprocessed
                        _save_player_cache_to_disk()

                for req, resp_data in zip(grouped_requests, output["responses"], strict=True):
                    if resp_data.get("type") == "error":
                        yield JsChallengeProviderResponse(req, None, str(resp_data.get("error")))
                    else:
                        yield JsChallengeProviderResponse(
                            req,
                            JsChallengeResponse(
                                req.type,
                                NChallengeOutput(resp_data["data"])
                                if req.type is JsChallengeType.N
                                else SigChallengeOutput(resp_data["data"]),
                            ),
                        )

        def _run_js_runtime(self, stdin: str) -> str:
            ctx = quickjs.Context()
            ctx.eval(
                "globalThis.__ejs_out = ''; "
                "globalThis.console = {"
                "  log: (...a) => { globalThis.__ejs_out = a.map(String).join(' '); },"
                "  error: () => {}, warn: () => {}"
                "};"
            )
            ctx.eval(stdin)
            res = str(ctx.eval("globalThis.__ejs_out"))
            if not res:
                raise JsChallengeProviderError("Salida vacía de quickjs-ng")
            return res

    @register_preference(InProcessQuickJSJCP)
    def _pyquickjs_preference(
        provider: JsChallengeProvider, requests: list[JsChallengeRequest]
    ) -> int:
        return 2500

    register_quickjs_ejs_provider._registered = True  # type: ignore[attr-defined]
    logger.info("Motor ligero YouTube EJS (quickjs-ng en memoria) activado.")
    return True


register_quickjs_ejs_provider()


@dataclass
class YouTubeTrackResult:
    """Metadatos y URL de stream extraídos desde YouTube."""

    video_id: str
    title: str
    artist: str
    duration_ms: int
    artwork_url: str
    webpage_url: str
    stream_url: str
    quality_label: str
    fetched_at: float


class YouTubeSourceService:
    """Servicio asíncrono de búsqueda y refresco de streams de YouTube."""

    # Los enlaces firmados de googlevideo caducan tras unas horas; refrescamos si > 20 min
    STREAM_TTL_SECONDS = 20 * 60

    def __init__(self, cookies_file: Optional[Path] = None) -> None:
        self._cookies_file = cookies_file
        self._warmup_task: Optional[asyncio.Task[None]] = None

    def _resolve_cookies_file(self) -> Optional[Path]:
        """Detecta dinámicamente `data/youtube_cookies.txt` sin requerir reinicio tras subirlo."""
        if self._cookies_file and self._cookies_file.is_file():
            return self._cookies_file
        default_cookies = DATA_DIR / "youtube_cookies.txt"
        if default_cookies.is_file():
            return default_cookies
        return None

    def start_background_warmup(self) -> None:
        """Pre-compila en segundo plano el player JS de YouTube si aún no existe en disco."""
        with _CACHE_LOCK:
            _load_player_cache_from_disk()
            if _MEM_PLAYER_CACHE:
                logger.info(
                    "Caché de player YouTube cargada desde disco (%d entrada(s)).",
                    len(_MEM_PLAYER_CACHE),
                )
                return

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _warmup() -> None:
            try:
                await asyncio.sleep(3.0)
                logger.info("Pre-calentando caché JS de YouTube en segundo plano...")
                await asyncio.to_thread(
                    self._extract_sync,
                    "https://www.youtube.com/watch?v=jNQXAC9IVRw",
                    self._resolve_cookies_file(),
                )
                logger.info("Caché JS de YouTube lista en data/yt_player_cache.json.")
            except Exception as exc:
                logger.debug("Warmup de YouTube omitido: %s", exc)

        self._warmup_task = loop.create_task(_warmup())

    async def search_or_extract(self, query: str) -> Optional[YouTubeTrackResult]:
        """Busca en YouTube (texto o URL) y devuelve la pista lista para reproducir/encolar."""
        cleaned = query.strip()
        if not cleaned:
            return None

        target = cleaned if _URL_RE.match(cleaned) else f"ytsearch1:{cleaned}"
        return await asyncio.to_thread(self._extract_sync, target, self._resolve_cookies_file())

    async def resolve_fresh_stream_url(
        self,
        webpage_url: str,
        cached_url: str = "",
        cached_at: float = 0.0,
    ) -> Optional[str]:
        """Devuelve la URL en caché si sigue fresca o extrae una nueva justo antes de sonar."""
        if cached_url and cached_at > 0 and (time.monotonic() - cached_at) < self.STREAM_TTL_SECONDS:
            return cached_url

        refreshed = await asyncio.to_thread(
            self._extract_sync, webpage_url, self._resolve_cookies_file()
        )
        return refreshed.stream_url if refreshed else None

    @staticmethod
    def _extract_sync(
        target: str,
        cookies_file: Optional[Path] = None,
    ) -> Optional[YouTubeTrackResult]:
        opts = dict(_YDL_BASE_OPTS)
        if cookies_file and cookies_file.is_file():
            opts["cookiefile"] = str(cookies_file)
            # `tv_samsung` y `tv` aceptan cookies + EJS sin exigir GVS PO Token;
            # `web_safari` y `visionos` quedan como respaldo automático.
            opts["extractor_args"] = {
                "youtube": {
                    "player_client": ["tv_samsung", "tv", "web_safari", "visionos"],
                }
            }
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(target, download=False)
        except Exception as exc:
            err_text = str(exc)
            logger.error("Error extrayendo de YouTube (%s): %s", target, err_text)
            lowered = err_text.lower()
            if (
                "not a bot" in lowered
                or "confirm your age" in lowered
                or "--cookies" in lowered
            ):
                raise YouTubeAuthRequiredError(err_text) from exc
            return None

        if not info:
            return None

        if "entries" in info:
            entries = [e for e in (info.get("entries") or []) if e]
            if not entries:
                return None
            info = entries[0]

        stream_url = str(info.get("url") or "")
        if not stream_url:
            return None

        video_id = str(info.get("id") or "")
        title = str(info.get("track") or info.get("title") or "Video sin título").strip()
        artist = str(
            info.get("artist") or info.get("uploader") or info.get("channel") or "YouTube"
        ).strip()

        duration_s = info.get("duration") or 0
        try:
            duration_ms = max(0, int(float(duration_s) * 1000))
        except (TypeError, ValueError):
            duration_ms = 0

        webpage_url = str(
            info.get("webpage_url")
            or info.get("original_url")
            or (f"https://www.youtube.com/watch?v={video_id}" if video_id else target)
        )
        artwork_url = str(info.get("thumbnail") or "")

        abr = info.get("abr")
        acodec = str(info.get("acodec") or "").upper()
        if abr:
            try:
                quality_label = f"{acodec or 'Audio'} ~{int(round(float(abr)))} kbps"
            except (TypeError, ValueError):
                quality_label = acodec or "YouTube Audio"
        else:
            quality_label = acodec if acodec and acodec != "NONE" else "YouTube Best Audio"

        return YouTubeTrackResult(
            video_id=video_id,
            title=title,
            artist=artist,
            duration_ms=duration_ms,
            artwork_url=artwork_url,
            webpage_url=webpage_url,
            stream_url=stream_url,
            quality_label=quality_label,
            fetched_at=time.monotonic(),
        )
