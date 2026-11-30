"""
Búsqueda de catálogo y resolución de streams de Qobuz para `/playqobuz`.

Reutiliza el `QobuzAPIClient` autenticado por OAuth a través del panel web de
`qobuz-proxy` (`http://localhost:8689`), respetando la calidad configurada y el
fallback automático de formatos.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

from qobuz_proxy.auth.api_client import QobuzAPIClient
from qobuz_proxy.playback.metadata import AudioQuality

logger = logging.getLogger(__name__)

# Soporta URLs como:
# - https://open.qobuz.com/track/12345678
# - https://play.qobuz.com/track/12345678
# - https://www.qobuz.com/us-en/album/.../12345678 (cuando contiene /track/<id>)
_QOBUZ_TRACK_URL_RE = re.compile(
    r"(?:open\.qobuz\.com|play\.qobuz\.com|www\.qobuz\.com)/(?:[a-z-]+/)?track/(\d+)",
    re.IGNORECASE,
)


@dataclass
class QobuzTrackResult:
    """Resultado de búsqueda de una pista en el catálogo de Qobuz."""

    track_id: str
    title: str
    artist: str
    album: str
    duration_ms: int
    artwork_url: str
    external_url: str
    hires: bool = False
    max_bit_depth: int = 16
    max_sampling_rate: float = 44.1


class QobuzCatalogService:
    """Cliente de búsqueda y obtención de URLs firmadas para `/playqobuz`."""

    QUALITY_FALLBACK_ORDER = [27, 7, 6, 5]

    def __init__(
        self,
        api_client_getter: Callable[[], Optional[QobuzAPIClient]],
        max_quality: int = 6,
    ) -> None:
        self._get_api_client = api_client_getter
        self._max_quality = max_quality

    @property
    def is_authenticated(self) -> bool:
        """Indica si ya existe una sesión OAuth válida de Qobuz."""
        client = self._get_api_client()
        return bool(client is not None and client.user_auth_token)

    def _quality_candidates(self) -> list[int]:
        if self._max_quality in self.QUALITY_FALLBACK_ORDER:
            idx = self.QUALITY_FALLBACK_ORDER.index(self._max_quality)
            return self.QUALITY_FALLBACK_ORDER[idx:]
        return list(self.QUALITY_FALLBACK_ORDER)

    async def search_track(self, query: str) -> Optional[QobuzTrackResult]:
        """
        Busca la mejor coincidencia en Qobuz por texto o URL directa de pista.
        """
        results = await self.search_tracks(query, limit=5)
        return results[0] if results else None

    async def search_tracks(self, query: str, limit: int = 5) -> list[QobuzTrackResult]:
        """Busca pistas en el catálogo de Qobuz o resuelve un enlace directo."""
        client = self._get_api_client()
        if client is None or not client.user_auth_token:
            raise RuntimeError("No hay sesión activa de Qobuz. Inicia sesión en el panel web OAuth.")

        cleaned = query.strip()
        if not cleaned:
            return []

        # 1. ¿Es URL directa de pista de Qobuz o ID numérico exacto?
        direct_id = self._extract_track_id(cleaned)
        if direct_id:
            single = await self.get_track_by_id(direct_id)
            return [single] if single else []

        # 2. Búsqueda firmada en catálogo Qobuz (track/search)
        params: dict[str, Any] = {
            "query": cleaned,
            "limit": max(1, min(limit, 20)),
            "app_id": client.app_id,
        }
        response = await client._request_signed("track", "search", params=params)
        if not response:
            return []

        tracks_container = response.get("tracks") or {}
        items = tracks_container.get("items") or []
        if not isinstance(items, list):
            return []

        parsed: list[QobuzTrackResult] = []
        fallback_unstreamable: list[QobuzTrackResult] = []

        for raw in items:
            if not isinstance(raw, dict):
                continue
            item = self._parse_track_item(raw)
            if item is None:
                continue
            if raw.get("streamable", True):
                parsed.append(item)
            else:
                fallback_unstreamable.append(item)

        return (parsed or fallback_unstreamable)[:limit]

    async def get_track_by_id(self, track_id: str) -> Optional[QobuzTrackResult]:
        """Obtiene metadatos detallados de una pista por su `track_id`."""
        client = self._get_api_client()
        if client is None or not client.user_auth_token:
            return None

        params = {"track_id": str(track_id), "app_id": client.app_id}
        raw = await client._request_signed("track", "get", params=params)
        if not raw or not isinstance(raw, dict):
            return None
        return self._parse_track_item(raw)

    async def resolve_stream_url(self, track_id: str) -> Optional[tuple[str, str]]:
        """
        Solicita una URL de streaming fresca (`track/getFileUrl`) justo antes de reproducir.

        Returns:
            Tupla `(streaming_url, etiqueta_calidad)` o `None` si no está disponible.
        """
        client = self._get_api_client()
        if client is None or not client.user_auth_token:
            return None

        for quality in self._quality_candidates():
            result = await client.get_track_url(str(track_id), quality)
            if result and result.get("url"):
                actual_fmt = int(result.get("format_id", quality))
                bit_depth = result.get("bit_depth")
                sample_rate = result.get("sampling_rate")
                if bit_depth and sample_rate:
                    sr_clean = (
                        f"{float(sample_rate):g}"
                        if isinstance(sample_rate, (int, float))
                        else str(sample_rate)
                    )
                    fmt_prefix = "MP3 320 kbps" if actual_fmt == 5 else "FLAC"
                    if actual_fmt == 5:
                        quality_label = fmt_prefix
                    else:
                        quality_label = f"{fmt_prefix} {bit_depth}-bit / {sr_clean} kHz"
                else:
                    quality_label = AudioQuality.get_name(actual_fmt)
                return str(result["url"]), quality_label

        logger.warning("No se pudo obtener URL reproducible en Qobuz para track_id=%s", track_id)
        return None

    @staticmethod
    def _extract_track_id(query: str) -> Optional[str]:
        match = _QOBUZ_TRACK_URL_RE.search(query)
        if match:
            return match.group(1)
        if query.isdigit() and len(query) >= 5:
            return query
        return None

    @staticmethod
    def _parse_track_item(raw: dict[str, Any]) -> Optional[QobuzTrackResult]:
        raw_id = raw.get("id")
        if raw_id is None:
            return None
        track_id = str(raw_id)

        title = str(raw.get("title") or "Pista sin título").strip()
        version = str(raw.get("version") or "").strip()
        if version and version.lower() not in title.lower():
            title = f"{title} ({version})"

        artist = ""
        performer = raw.get("performer")
        if isinstance(performer, dict):
            artist = str(performer.get("name") or "").strip()

        album_title = ""
        artwork_url = ""
        album = raw.get("album")
        if isinstance(album, dict):
            album_title = str(album.get("title") or "").strip()
            if not artist:
                album_artist = album.get("artist")
                if isinstance(album_artist, dict):
                    artist = str(album_artist.get("name") or "").strip()
            image = album.get("image")
            if isinstance(image, dict):
                artwork_url = str(
                    image.get("large") or image.get("small") or image.get("thumbnail") or ""
                )

        if not artist:
            artist = "Artista desconocido"

        duration_s = raw.get("duration") or 0
        try:
            duration_ms = max(0, int(float(duration_s) * 1000))
        except (TypeError, ValueError):
            duration_ms = 0

        max_bd = int(raw.get("maximum_bit_depth") or 16)
        try:
            max_sr = float(raw.get("maximum_sampling_rate") or 44.1)
        except (TypeError, ValueError):
            max_sr = 44.1

        return QobuzTrackResult(
            track_id=track_id,
            title=title,
            artist=artist,
            album=album_title,
            duration_ms=duration_ms,
            artwork_url=artwork_url,
            external_url=f"https://open.qobuz.com/track/{track_id}",
            hires=bool(raw.get("hires_streamable") or max_bd > 16),
            max_bit_depth=max_bd,
            max_sampling_rate=max_sr,
        )
