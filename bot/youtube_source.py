"""
Extractor asíncrono de audio desde YouTube mediante `yt-dlp` para `/play`.

Ejecuta las consultas bloqueantes en un hilo (`asyncio.to_thread`) para no
bloquear el bucle de eventos de Discord ni el envío de paquetes Opus cada 20 ms.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import yt_dlp

from bot.config import DATA_DIR

logger = logging.getLogger(__name__)

_URL_RE = re.compile(r"^https?://", re.IGNORECASE)

_YDL_BASE_OPTS: dict[str, Any] = {
    "format": "bestaudio/best",
    "noplaylist": True,
    "quiet": True,
    "no_warnings": True,
    "default_search": "ytsearch1",
    "source_address": "0.0.0.0",
    "extract_flat": False,
}


class YouTubeAuthRequiredError(RuntimeError):
    """YouTube bloqueó la consulta anónima desde la IP del servidor (anti-bot o edad)."""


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

    def _resolve_cookies_file(self) -> Optional[Path]:
        """Detecta dinámicamente `data/youtube_cookies.txt` sin requerir reinicio tras subirlo."""
        if self._cookies_file and self._cookies_file.is_file():
            return self._cookies_file
        default_cookies = DATA_DIR / "youtube_cookies.txt"
        if default_cookies.is_file():
            return default_cookies
        return None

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
