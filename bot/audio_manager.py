"""
Coordinador central de reproducción híbrida (`AudioManager`).

Arbitra entre:
1. **Qobuz Connect** en tiempo real desde la app móvil/PC del dueño (prioridad en vivo).
2. **`/playqobuz`** (catálogo de Qobuz, condicionado a la presencia de `OWNER_DISCORD_ID`).
3. **`/play`** (YouTube con `yt-dlp`, libre para cualquier miembro del servidor).

Además protege la cuenta de Qobuz deteniendo streams y limpiando pistas de Qobuz en cola
en cuanto el dueño abandona el canal de voz, dejando continuar las pistas de YouTube.
"""

from __future__ import annotations

import asyncio
import collections
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Callable, Deque, Optional

import discord
from qobuz_proxy.backends import BackendTrackMetadata
from qobuz_proxy.playback.metadata import AudioQuality

from bot.config import BotSettings
from bot.now_playing import (
    TrackOrigin,
    build_now_playing_embed,
    update_bot_listening_activity,
)
from bot.qobuz_search import QobuzCatalogService, QobuzTrackResult
from bot.youtube_source import YouTubeSourceService, YouTubeTrackResult

if TYPE_CHECKING:
    from qobuz_proxy.playback.player import QobuzPlayer

    from bot.discord_backend import DiscordVoiceBackend

logger = logging.getLogger(__name__)

EMPTY_CHANNEL_DISCONNECT_SECONDS = 45.0


class PlaybackMode(str, Enum):
    """Modo activo del reproductor."""

    IDLE = "idle"
    QUEUE = "queue"
    QOBUZ_CONNECT = "qobuz_connect"


@dataclass
class QueueItem:
    """Elemento unificado de la cola híbrida (YouTube o `/playqobuz`)."""

    origin: TrackOrigin
    title: str
    artist: str
    album: str = ""
    duration_ms: int = 0
    artwork_url: str = ""
    external_url: str = ""
    quality_label: str = ""
    requested_by_name: str = ""
    requested_by_id: int = 0

    # Campos específicos por proveedor para resolver/refrescar la URL justo al reproducir
    qobuz_track_id: str = ""
    youtube_webpage_url: str = ""
    cached_stream_url: str = ""
    cached_stream_at: float = 0.0

    @classmethod
    def from_youtube(
        cls,
        yt: YouTubeTrackResult,
        requester_name: str,
        requester_id: int,
    ) -> "QueueItem":
        return cls(
            origin=TrackOrigin.YOUTUBE,
            title=yt.title,
            artist=yt.artist,
            duration_ms=yt.duration_ms,
            artwork_url=yt.artwork_url,
            external_url=yt.webpage_url,
            quality_label=yt.quality_label,
            requested_by_name=requester_name,
            requested_by_id=requester_id,
            youtube_webpage_url=yt.webpage_url,
            cached_stream_url=yt.stream_url,
            cached_stream_at=yt.fetched_at,
        )

    @classmethod
    def from_qobuz(
        cls,
        qb: QobuzTrackResult,
        requester_name: str,
        requester_id: int,
    ) -> "QueueItem":
        quality_hint = (
            f"Hi-Res {qb.max_bit_depth}-bit/{qb.max_sampling_rate:g}kHz"
            if qb.hires
            else "FLAC Lossless"
        )
        return cls(
            origin=TrackOrigin.QOBUZ_SEARCH,
            title=qb.title,
            artist=qb.artist,
            album=qb.album,
            duration_ms=qb.duration_ms,
            artwork_url=qb.artwork_url,
            external_url=qb.external_url,
            quality_label=quality_hint,
            requested_by_name=requester_name,
            requested_by_id=requester_id,
            qobuz_track_id=qb.track_id,
        )


@dataclass
class ConnectTrackState:
    """Metadatos activos cuando suena una sesión de Qobuz Connect."""

    metadata: BackendTrackMetadata
    quality_label: str
    paused: bool = False


@dataclass
class NowPlayingSnapshot:
    """Instantánea unificada para `/nowplaying`."""

    origin: TrackOrigin
    title: str
    artist: str
    album: str
    duration_ms: int
    position_ms: int
    artwork_url: str
    external_url: str
    quality_label: str
    requested_by: str
    paused: bool


class AudioManager:
    """Gestor de reproducción, cola híbrida, conexión de voz y reglas de presencia."""

    def __init__(
        self,
        *,
        bot: discord.Client,
        settings: BotSettings,
        qobuz_catalog: QobuzCatalogService,
        youtube_service: YouTubeSourceService,
        connect_player_getter: Optional[Callable[[], Optional["QobuzPlayer"]]] = None,
    ) -> None:
        self._bot = bot
        self._settings = settings
        self._qobuz_catalog = qobuz_catalog
        self._youtube = youtube_service
        self._get_connect_player = connect_player_getter

        self._lock = asyncio.Lock()
        self._queue: Deque[QueueItem] = collections.deque()
        self._mode: PlaybackMode = PlaybackMode.IDLE
        self._current_item: Optional[QueueItem] = None
        self._connect_state: Optional[ConnectTrackState] = None
        self._connect_backend: Optional["DiscordVoiceBackend"] = None

        # Seguimiento de tiempo en pistas de cola (/play y /playqobuz)
        self._queue_base_pos_ms: int = 0
        self._queue_started_monotonic: float = 0.0
        self._queue_paused: bool = False
        self._volume: float = 0.80  # 0.0 - 1.0 para pistas de cola

        # Token incremental para ignorar callbacks `after` de streams cancelados a propósito
        self._playback_token: int = 0

        # Canal de texto reciente para publicar avisos y tarjetas Now Playing
        self._last_text_channel: Optional[discord.abc.Messageable] = None
        self._active_guild_id: Optional[int] = settings.discord_guild_id
        self._empty_disconnect_task: Optional[asyncio.Task[None]] = None

    # =========================================================================
    # Propiedades y Registro
    # =========================================================================

    @property
    def settings(self) -> BotSettings:
        return self._settings

    @property
    def mode(self) -> PlaybackMode:
        return self._mode

    @property
    def qobuz_catalog(self) -> QobuzCatalogService:
        return self._qobuz_catalog

    @property
    def youtube_service(self) -> YouTubeSourceService:
        return self._youtube

    def register_connect_backend(self, backend: "DiscordVoiceBackend") -> None:
        """Registra la instancia activa de `DiscordVoiceBackend`."""
        self._connect_backend = backend

    def set_connect_player_getter(
        self, getter: Callable[[], Optional["QobuzPlayer"]]
    ) -> None:
        """Inyecta función para obtener el `QobuzPlayer` activo de `qobuz-proxy`."""
        self._get_connect_player = getter

    def remember_text_channel(self, channel: Optional[discord.abc.Messageable]) -> None:
        """Recuerda el último canal de texto donde se interactuó con el bot."""
        if channel is not None:
            self._last_text_channel = channel
            guild = getattr(channel, "guild", None)
            if guild is not None:
                self._active_guild_id = guild.id

    # =========================================================================
    # Reglas de Presencia del Dueño
    # =========================================================================

    def is_owner_in_channel(self, channel: Optional[discord.abc.Connectable]) -> bool:
        """
        Verifica si `OWNER_DISCORD_ID` está conectado actualmente en `channel`.

        Consulta tanto `voice_states` (que funciona sin Privileged Members Intent)
        como `members` (para compatibilidad con mocks y caché completa).
        """
        if channel is None:
            return False
        voice_states = getattr(channel, "voice_states", None)
        if isinstance(voice_states, dict) and self._settings.owner_discord_id in voice_states:
            return True
        members = getattr(channel, "members", [])
        return any(getattr(m, "id", 0) == self._settings.owner_discord_id for m in members)

    def _has_humans_in_channel(self, channel: Optional[discord.abc.Connectable]) -> bool:
        """Devuelve True si hay al menos una persona no-bot en el canal de voz."""
        if channel is None:
            return False
        bot_id = self._bot.user.id if self._bot.user else 0
        guild = getattr(channel, "guild", None)

        voice_states = getattr(channel, "voice_states", None)
        if isinstance(voice_states, dict) and voice_states:
            for uid in voice_states:
                if uid == bot_id:
                    continue
                member = guild.get_member(uid) if guild else None
                if member is not None and member.bot:
                    continue
                return True
            return False

        members = getattr(channel, "members", [])
        return any(not getattr(m, "bot", False) and getattr(m, "id", 0) != bot_id for m in members)

    def find_owner_voice_channel(
        self,
    ) -> Optional[discord.VoiceChannel | discord.StageChannel]:
        """Busca en qué canal de voz se encuentra el dueño del bot."""
        guilds_to_check: list[discord.Guild] = []
        if self._settings.discord_guild_id:
            target_guild = self._bot.get_guild(self._settings.discord_guild_id)
            if target_guild is not None:
                guilds_to_check.append(target_guild)
        for g in self._bot.guilds:
            if g not in guilds_to_check:
                guilds_to_check.append(g)

        for guild in guilds_to_check:
            member = guild.get_member(self._settings.owner_discord_id)
            if member and member.voice and member.voice.channel:
                return member.voice.channel
            for ch in list(guild.voice_channels) + list(guild.stage_channels):
                if self.is_owner_in_channel(ch):
                    return ch
        return None

    def check_playqobuz_permission(
        self,
        requester: discord.Member,
        voice_channel: Optional[discord.VoiceChannel | discord.StageChannel],
    ) -> tuple[bool, str]:
        """
        Comprueba si se permite ejecutar `/playqobuz` según las reglas del servidor.

        Returns:
            `(permitido, mensaje_error_amigable)`
        """
        if voice_channel is None:
            return (
                False,
                "🔊 Primero debes unirte a un canal de voz para reproducir música.",
            )

        if not self.is_owner_in_channel(voice_channel):
            return (
                False,
                "🔒 **Qobuz** solo está activo cuando el dueño del servidor está presente en este "
                "mismo canal de voz.\n💡 ¡Usa `/play <canción>` para reproducir libremente desde **YouTube**!",
            )

        if (
            not self._settings.qobuz_allow_others_when_owner_present
            and requester.id != self._settings.owner_discord_id
        ):
            return (
                False,
                "🔒 `/playqobuz` está configurado solo para uso directo del dueño. "
                "Puedes usar `/play <canción>` con **YouTube**.",
            )

        if not self._qobuz_catalog.is_authenticated:
            return (
                False,
                f"🔑 La cuenta de Qobuz aún no tiene sesión iniciada.\n"
                f"Abre `http://localhost:{self._settings.webui_port}` en el PC del bot e inicia sesión con Qobuz.",
            )

        return True, ""

    # =========================================================================
    # Gestión de Conexión a Canal de Voz
    # =========================================================================

    async def ensure_voice_connected(
        self,
        target_channel: discord.VoiceChannel | discord.StageChannel,
    ) -> discord.VoiceClient:
        """Conecta o mueve el bot al canal de voz indicado (con cifrado DAVE vía discord.py)."""
        self._cancel_empty_disconnect_timer()
        guild = target_channel.guild
        self._active_guild_id = guild.id
        vc: Optional[discord.VoiceClient] = guild.voice_client  # type: ignore[assignment]

        if vc is not None and vc.is_connected():
            if vc.channel != target_channel:
                await vc.move_to(target_channel)
            return vc

        if vc is not None:
            try:
                await vc.disconnect(force=True)
            except Exception:
                pass

        connected_vc = await target_channel.connect(self_deaf=True)
        return connected_vc

    def _get_active_voice_client(self) -> Optional[discord.VoiceClient]:
        if self._active_guild_id:
            guild = self._bot.get_guild(self._active_guild_id)
            if guild and guild.voice_client:
                return guild.voice_client  # type: ignore[return-value]
        for vc in self._bot.voice_clients:
            if isinstance(vc, discord.VoiceClient) and vc.is_connected():
                return vc
        return None

    # =========================================================================
    # Flujo 1: Qobuz Connect (Prioridad en Vivo)
    # =========================================================================

    async def play_qobuz_connect_stream(
        self,
        *,
        url: str,
        metadata: BackendTrackMetadata,
        position_ms: int,
        volume: int,
        send_embed: bool,
        on_natural_end: Callable[[], None],
        on_error: Callable[[str], None],
    ) -> bool:
        """
        Inicia o reposiciona (seek) el stream en tiempo real recibido desde Qobuz Connect.

        Si el dueño está en un canal de voz, entra automáticamente y toma prioridad sobre la cola.
        """
        async with self._lock:
            owner_channel = self.find_owner_voice_channel()
            if owner_channel is None:
                return False

            vc = await self.ensure_voice_connected(owner_channel)

            # Si había una pista de cola sonando, invalidamos su callback `after`
            self._playback_token += 1
            token = self._playback_token
            if vc.is_playing() or vc.is_paused():
                vc.stop()

            self._current_item = None
            self._queue_paused = False
            self._mode = PlaybackMode.QOBUZ_CONNECT

            quality_label = self._format_connect_quality(metadata)
            self._connect_state = ConnectTrackState(
                metadata=metadata,
                quality_label=quality_label,
                paused=False,
            )

            source = self._create_ffmpeg_source(
                url=url,
                position_ms=position_ms,
                volume_float=max(0.0, min(1.0, volume / 100.0)),
            )

            loop = asyncio.get_running_loop()

            def _after_cb(err: Optional[Exception]) -> None:
                asyncio.run_coroutine_threadsafe(
                    self._on_connect_after(token, err, on_natural_end, on_error),
                    loop,
                )

            target_kbps = max(64, min(512, int(getattr(owner_channel, "bitrate", 96_000)) // 1000))
            vc.play(
                source,
                after=_after_cb,
                application="audio",
                bitrate=target_kbps,
                bandwidth="full",
                signal_type="music",
            )

        await update_bot_listening_activity(self._bot, metadata.title, metadata.artist)

        if send_embed:
            embed = build_now_playing_embed(
                origin=TrackOrigin.QOBUZ_CONNECT,
                title=metadata.title or f"Track {metadata.track_id}",
                artist=metadata.artist or "Qobuz",
                album=metadata.album,
                duration_ms=metadata.duration_ms,
                artwork_url=metadata.artwork_url,
                external_url=(
                    f"https://open.qobuz.com/track/{metadata.track_id}"
                    if metadata.track_id
                    else ""
                ),
                quality_label=quality_label,
                requested_by="App Qobuz Connect",
            )
            await self._send_to_music_channel(embed=embed, fallback_voice_channel=owner_channel)

        return True

    async def _on_connect_after(
        self,
        token: int,
        err: Optional[Exception],
        on_natural_end: Callable[[], None],
        on_error: Callable[[str], None],
    ) -> None:
        if token != self._playback_token:
            return
        if err is not None:
            on_error(str(err))
        else:
            on_natural_end()

    async def pause_qobuz_connect(self) -> None:
        """Pausa `VoiceClient` por orden de la app de Qobuz Connect."""
        async with self._lock:
            vc = self._get_active_voice_client()
            if vc and vc.is_playing():
                vc.pause()
            if self._connect_state:
                self._connect_state.paused = True

    async def resume_qobuz_connect(self) -> bool:
        """Reanuda `VoiceClient` por orden de la app de Qobuz Connect."""
        async with self._lock:
            owner_channel = self.find_owner_voice_channel()
            if owner_channel is None:
                return False
            vc = self._get_active_voice_client()
            if vc is None or not vc.is_connected():
                return False
            if vc.is_paused():
                vc.resume()
            if self._connect_state:
                self._connect_state.paused = False
            return vc.is_playing()

    async def stop_qobuz_connect(self, *, changing_track: bool = False) -> None:
        """Detiene el stream actual de Qobuz Connect."""
        resume_queue = False
        async with self._lock:
            self._playback_token += 1
            vc = self._get_active_voice_client()
            if vc and (vc.is_playing() or vc.is_paused()):
                vc.stop()

            if not changing_track:
                self._connect_state = None
                if self._mode == PlaybackMode.QOBUZ_CONNECT:
                    self._mode = PlaybackMode.IDLE
                if self._queue and vc and vc.is_connected():
                    resume_queue = True

        if not changing_track:
            if resume_queue:
                await self._start_next_from_queue()
            else:
                await update_bot_listening_activity(self._bot, None)

    def set_qobuz_connect_volume(self, level_0_100: int) -> None:
        """Ajusta el volumen PCM en caliente durante Qobuz Connect."""
        vc = self._get_active_voice_client()
        if vc and isinstance(vc.source, discord.PCMVolumeTransformer):
            vc.source.volume = max(0.0, min(1.0, level_0_100 / 100.0))

    @staticmethod
    def _format_connect_quality(metadata: BackendTrackMetadata) -> str:
        if metadata.bit_depth and metadata.sample_rate:
            khz = metadata.sample_rate / 1000.0
            return f"FLAC {metadata.bit_depth}-bit / {khz:g} kHz"
        return AudioQuality.get_name(AudioQuality.FLAC_CD)

    # =========================================================================
    # Flujo 2 y 3: Cola Híbrida (`/play` YouTube + `/playqobuz` Qobuz)
    # =========================================================================

    async def enqueue_and_play(
        self,
        *,
        item: QueueItem,
        voice_channel: discord.VoiceChannel | discord.StageChannel,
        text_channel: Optional[discord.abc.Messageable] = None,
    ) -> tuple[bool, int]:
        """
        Encola una pista y, si el reproductor está libre, comienza a reproducirla de inmediato.

        Returns:
            `(empezo_ahora, posicion_en_cola)`
            Si `empezo_ahora` es `True`, `posicion_en_cola` es `0`.
        """
        self.remember_text_channel(text_channel)

        should_start_now = False
        interrupt_paused_connect = False
        async with self._lock:
            await self.ensure_voice_connected(voice_channel)
            self._queue.append(item)
            queue_pos = len(self._queue)
            if self._mode == PlaybackMode.IDLE:
                should_start_now = True
            elif (
                self._mode == PlaybackMode.QOBUZ_CONNECT
                and self._connect_state is not None
                and self._connect_state.paused
            ):
                # Si Qobuz Connect estaba en pausa y alguien pide música con /play o /playqobuz,
                # liberamos la sesión pausada para que la nueva canción arranque de inmediato.
                self._playback_token += 1
                vc = self._get_active_voice_client()
                if vc and (vc.is_playing() or vc.is_paused()):
                    vc.stop()
                self._connect_state = None
                self._mode = PlaybackMode.IDLE
                should_start_now = True
                interrupt_paused_connect = True

        if interrupt_paused_connect and self._connect_backend is not None:
            await self._connect_backend.interrupt_from_discord()

        if should_start_now:
            await self._start_next_from_queue()
            return True, 0

        return False, queue_pos

    async def _start_next_from_queue(self) -> None:
        """Extrae la siguiente pista válida de la cola y arranca FFmpeg."""
        while True:
            async with self._lock:
                if self._mode == PlaybackMode.QOBUZ_CONNECT:
                    return

                vc = self._get_active_voice_client()
                if vc is None or not vc.is_connected() or vc.channel is None:
                    self._mode = PlaybackMode.IDLE
                    self._current_item = None
                    await update_bot_listening_activity(self._bot, None)
                    return

                if not self._queue:
                    self._mode = PlaybackMode.IDLE
                    self._current_item = None
                    self._queue_paused = False
                    await update_bot_listening_activity(self._bot, None)
                    return

                next_item = self._queue.popleft()

                # Verificar presencia del dueño justo antes de sonar una pista de Qobuz
                if next_item.origin == TrackOrigin.QOBUZ_SEARCH and not self.is_owner_in_channel(
                    vc.channel
                ):
                    logger.info(
                        "Omitiendo pista Qobuz '%s' porque el dueño ya no está en el canal",
                        next_item.title,
                    )
                    continue

                self._mode = PlaybackMode.QUEUE
                self._current_item = next_item

            # Resolver URL fresca fuera del lock para no bloquear comandos durante I/O HTTP
            resolved = await self._resolve_item_stream(next_item)
            if not resolved:
                await self._send_to_music_channel(
                    content=f"⚠️ No se pudo obtener el audio de **{next_item.title}**, saltando a la siguiente pista..."
                )
                continue

            stream_url, updated_quality = resolved
            if updated_quality:
                next_item.quality_label = updated_quality

            async with self._lock:
                # Comprobar que Qobuz Connect no haya tomado control mientras resolvíamos la URL
                if self._mode == PlaybackMode.QOBUZ_CONNECT:
                    self._queue.appendleft(next_item)
                    return

                vc = self._get_active_voice_client()
                if vc is None or not vc.is_connected():
                    self._mode = PlaybackMode.IDLE
                    self._current_item = None
                    return

                self._playback_token += 1
                token = self._playback_token
                if vc.is_playing() or vc.is_paused():
                    vc.stop()

                source = self._create_ffmpeg_source(
                    url=stream_url,
                    position_ms=0,
                    volume_float=self._volume,
                )
                self._queue_base_pos_ms = 0
                self._queue_started_monotonic = time.monotonic()
                self._queue_paused = False

                loop = asyncio.get_running_loop()

                def _after_queue(err: Optional[Exception]) -> None:
                    asyncio.run_coroutine_threadsafe(
                        self._on_queue_track_after(token, err),
                        loop,
                    )

                voice_chan = vc.channel
                target_kbps = max(64, min(512, int(getattr(voice_chan, "bitrate", 96_000)) // 1000))
                vc.play(
                    source,
                    after=_after_queue,
                    application="audio",
                    bitrate=target_kbps,
                    bandwidth="full",
                    signal_type="music",
                )

            await update_bot_listening_activity(self._bot, next_item.title, next_item.artist)

            embed = build_now_playing_embed(
                origin=next_item.origin,
                title=next_item.title,
                artist=next_item.artist,
                album=next_item.album,
                duration_ms=next_item.duration_ms,
                artwork_url=next_item.artwork_url,
                external_url=next_item.external_url,
                quality_label=next_item.quality_label,
                requested_by=next_item.requested_by_name,
            )
            await self._send_to_music_channel(embed=embed, fallback_voice_channel=voice_chan)
            return

    async def _resolve_item_stream(self, item: QueueItem) -> Optional[tuple[str, str]]:
        """Obtiene la URL directa reproducible para un `QueueItem`."""
        if item.origin == TrackOrigin.QOBUZ_SEARCH:
            return await self._qobuz_catalog.resolve_stream_url(item.qobuz_track_id)

        try:
            stream_url = await self._youtube.resolve_fresh_stream_url(
                webpage_url=item.youtube_webpage_url,
                cached_url=item.cached_stream_url,
                cached_at=item.cached_stream_at,
            )
        except Exception as exc:
            logger.warning("No se pudo refrescar el stream de YouTube para '%s': %s", item.title, exc)
            return None
        if not stream_url:
            return None
        return stream_url, item.quality_label

    async def _on_queue_track_after(self, token: int, err: Optional[Exception]) -> None:
        if token != self._playback_token:
            return
        if err is not None:
            logger.error("Error FFmpeg reproduciendo pista en cola: %s", err)
        await self._start_next_from_queue()

    # =========================================================================
    # Controles Unificados (Slash Commands: /pause, /resume, /skip, /stop, /leave)
    # =========================================================================

    async def pause_playback(self) -> tuple[bool, str]:
        """Pausa tanto la cola híbrida como una sesión activa de Qobuz Connect."""
        if self._mode == PlaybackMode.QOBUZ_CONNECT:
            player = self._get_connect_player() if self._get_connect_player else None
            if player is not None and await player.pause():
                return True, "⏸️ Reproducción de **Qobuz Connect** en pausa."
            if self._connect_backend is not None:
                await self._connect_backend.pause()
                return True, "⏸️ Reproducción de **Qobuz Connect** en pausa."
            return False, "No hay reproducción activa para pausar."

        async with self._lock:
            vc = self._get_active_voice_client()
            if self._mode != PlaybackMode.QUEUE or vc is None or not vc.is_playing():
                return False, "No hay ninguna canción sonando en este momento."
            self._queue_base_pos_ms = self._current_queue_position_ms()
            vc.pause()
            self._queue_paused = True
            return True, "⏸️ Canción pausada."

    async def resume_playback(self) -> tuple[bool, str]:
        """Reanuda la reproducción pausada."""
        if self._mode == PlaybackMode.QOBUZ_CONNECT:
            player = self._get_connect_player() if self._get_connect_player else None
            if player is not None and await player.play():
                return True, "▶️ Reproducción de **Qobuz Connect** reanudada."
            if self._connect_backend is not None and await self._connect_backend.resume():
                return True, "▶️ Reproducción de **Qobuz Connect** reanudada."
            return False, "No se pudo reanudar la sesión de Qobuz Connect."

        async with self._lock:
            vc = self._get_active_voice_client()
            if self._mode != PlaybackMode.QUEUE or vc is None or not vc.is_paused():
                return False, "No hay ninguna canción en pausa."
            vc.resume()
            self._queue_started_monotonic = time.monotonic()
            self._queue_paused = False
            return True, "▶️ Reproducción reanudada."

    async def skip_playback(self, requester: discord.Member) -> tuple[bool, str]:
        """Salta a la siguiente canción en la cola o en Qobuz Connect."""
        if self._mode == PlaybackMode.QOBUZ_CONNECT:
            if (
                not self._settings.qobuz_allow_others_when_owner_present
                and requester.id != self._settings.owner_discord_id
            ):
                return (
                    False,
                    "🔒 Solo el dueño puede saltar pistas durante una sesión de **Qobuz Connect**.",
                )
            player = self._get_connect_player() if self._get_connect_player else None
            if player is not None and await player.next_track():
                return True, "⏭️ Saltando a la siguiente pista en **Qobuz Connect**."
            return (
                False,
                "⏭️ Usa el botón Siguiente en tu app de Qobuz o agrega canciones a la cola de Qobuz Connect.",
            )

        async with self._lock:
            if self._mode != PlaybackMode.QUEUE or self._current_item is None:
                return False, "No hay ninguna canción sonando para saltar."
            skipped_title = self._current_item.title
            self._playback_token += 1
            vc = self._get_active_voice_client()
            if vc and (vc.is_playing() or vc.is_paused()):
                vc.stop()
            self._current_item = None

        await self._start_next_from_queue()
        return True, f"⏭️ Saltada: **{skipped_title}**"

    async def stop_all(self, requester: Optional[discord.Member] = None) -> tuple[bool, str]:
        """Detiene la reproducción actual y vacía la cola."""
        if (
            self._mode == PlaybackMode.QOBUZ_CONNECT
            and requester is not None
            and not self._settings.qobuz_allow_others_when_owner_present
            and requester.id != self._settings.owner_discord_id
        ):
            return (
                False,
                "🔒 Solo el dueño puede detener una sesión activa de **Qobuz Connect**.",
            )

        was_connect = self._mode == PlaybackMode.QOBUZ_CONNECT
        async with self._lock:
            self._playback_token += 1
            self._queue.clear()
            self._current_item = None
            self._connect_state = None
            self._queue_paused = False
            self._mode = PlaybackMode.IDLE

            vc = self._get_active_voice_client()
            if vc and (vc.is_playing() or vc.is_paused()):
                vc.stop()

        if was_connect and self._connect_backend is not None:
            await self._connect_backend.interrupt_from_discord()

        await update_bot_listening_activity(self._bot, None)
        return True, "⏹️ Reproducción detenida y cola vaciada."

    async def disconnect_voice(self, guild: discord.Guild) -> tuple[bool, str]:
        """Desconecta el bot del canal de voz limpiando el estado."""
        self._cancel_empty_disconnect_timer()
        await self.stop_all()
        vc: Optional[discord.VoiceClient] = guild.voice_client  # type: ignore[assignment]
        if vc and vc.is_connected():
            await vc.disconnect()
            return True, "👋 Desconectado del canal de voz."
        return False, "El bot no estaba conectado a ningún canal de voz."

    # =========================================================================
    # Consultas de Estado (`/nowplaying` y `/queue`)
    # =========================================================================

    async def get_now_playing_snapshot(self) -> Optional[NowPlayingSnapshot]:
        """Construye la información detallada de la pista actualmente en curso."""
        if self._mode == PlaybackMode.QOBUZ_CONNECT and self._connect_state is not None:
            meta = self._connect_state.metadata
            pos_ms = 0
            if self._connect_backend is not None:
                pos_ms = await self._connect_backend.get_position()
            return NowPlayingSnapshot(
                origin=TrackOrigin.QOBUZ_CONNECT,
                title=meta.title or f"Track {meta.track_id}",
                artist=meta.artist or "Qobuz",
                album=meta.album,
                duration_ms=meta.duration_ms,
                position_ms=pos_ms,
                artwork_url=meta.artwork_url,
                external_url=(
                    f"https://open.qobuz.com/track/{meta.track_id}" if meta.track_id else ""
                ),
                quality_label=self._connect_state.quality_label,
                requested_by="App Qobuz Connect",
                paused=self._connect_state.paused,
            )

        if self._mode == PlaybackMode.QUEUE and self._current_item is not None:
            item = self._current_item
            return NowPlayingSnapshot(
                origin=item.origin,
                title=item.title,
                artist=item.artist,
                album=item.album,
                duration_ms=item.duration_ms,
                position_ms=self._current_queue_position_ms(),
                artwork_url=item.artwork_url,
                external_url=item.external_url,
                quality_label=item.quality_label,
                requested_by=item.requested_by_name,
                paused=self._queue_paused,
            )

        return None

    def get_queue_view(
        self,
    ) -> tuple[Optional[str], list[tuple[TrackOrigin, str, str, int, str]]]:
        """Devuelve resumen de pista actual y lista de pistas en espera."""
        current_summary: Optional[str] = None
        if self._mode == PlaybackMode.QOBUZ_CONNECT and self._connect_state is not None:
            m = self._connect_state.metadata
            current_summary = (
                f"{TrackOrigin.QOBUZ_CONNECT.short_badge} **{m.title}** — {m.artist} "
                f"*(Qobuz Connect en vivo)*"
            )
        elif self._mode == PlaybackMode.QUEUE and self._current_item is not None:
            c = self._current_item
            current_summary = f"{c.origin.short_badge} **{c.title}** — {c.artist}"

        queued = [
            (it.origin, it.title, it.artist, it.duration_ms, it.requested_by_name)
            for it in self._queue
        ]
        return current_summary, queued

    def _current_queue_position_ms(self) -> int:
        pos = self._queue_base_pos_ms
        if not self._queue_paused and self._queue_started_monotonic > 0:
            pos += max(0, int((time.monotonic() - self._queue_started_monotonic) * 1000))
        if self._current_item and self._current_item.duration_ms > 0:
            pos = min(pos, self._current_item.duration_ms)
        return pos

    # =========================================================================
    # Guardián de Eventos de Voz (`on_voice_state_update`)
    # =========================================================================

    async def handle_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        """
        Vigila entradas y salidas en el canal de voz:
        - Si `OWNER_DISCORD_ID` sale del canal, detiene de inmediato cualquier reproducción
          de Qobuz (Qobuz Connect o `/playqobuz`) y purga las pistas de Qobuz en cola,
          dejando intacta la música de YouTube para los demás.
        - Si el dueño cambia de canal mientras usa Qobuz Connect, el bot lo sigue.
        - Si el canal queda vacío sin humanos, desconecta al bot tras unos segundos.
        """
        if member.bot:
            return

        vc: Optional[discord.VoiceClient] = member.guild.voice_client  # type: ignore[assignment]
        if vc is None or not vc.is_connected() or vc.channel is None:
            return

        bot_channel = vc.channel

        # Si alguien entró al canal del bot, cancelar temporizador de canal vacío
        if after.channel == bot_channel:
            self._cancel_empty_disconnect_timer()

        # Caso especial: movimiento o desconexión del DUEÑO
        if member.id == self._settings.owner_discord_id and before.channel == bot_channel:
            # 1) El dueño se movió a OTRO canal de voz del mismo servidor
            if after.channel is not None and after.channel != bot_channel:
                if self._mode == PlaybackMode.QOBUZ_CONNECT:
                    await vc.move_to(after.channel)
                    return

                if not self._has_humans_in_channel(bot_channel):
                    await vc.move_to(after.channel)
                    return

                # Quedan otros usuarios en el canal anterior: proteger cuenta Qobuz
                await self._protect_qobuz_on_owner_departure(bot_channel)
            # 2) El dueño se desconectó por completo de voz
            elif after.channel is None:
                await self._protect_qobuz_on_owner_departure(bot_channel)

        # Comprobar si el canal actual del bot quedó sin usuarios humanos
        current_vc: Optional[discord.VoiceClient] = member.guild.voice_client  # type: ignore[assignment]
        if current_vc and current_vc.is_connected() and current_vc.channel:
            if not self._has_humans_in_channel(current_vc.channel):
                self._schedule_empty_disconnect(member.guild)

    async def _protect_qobuz_on_owner_departure(
        self,
        voice_channel: discord.abc.Connectable,
    ) -> None:
        """Detiene streams activos de Qobuz y limpia Qobuz de la cola al salir el dueño."""
        purged_qobuz = 0
        stopped_connect = False
        stopped_qobuz_track = False

        async with self._lock:
            kept: Deque[QueueItem] = collections.deque()
            for item in self._queue:
                if item.origin == TrackOrigin.QOBUZ_SEARCH:
                    purged_qobuz += 1
                else:
                    kept.append(item)
            self._queue = kept

            vc = self._get_active_voice_client()

            if self._mode == PlaybackMode.QOBUZ_CONNECT:
                stopped_connect = True
                self._playback_token += 1
                if vc and (vc.is_playing() or vc.is_paused()):
                    vc.stop()
                self._connect_state = None
                self._mode = PlaybackMode.IDLE

            elif (
                self._mode == PlaybackMode.QUEUE
                and self._current_item is not None
                and self._current_item.origin == TrackOrigin.QOBUZ_SEARCH
            ):
                stopped_qobuz_track = True
                self._playback_token += 1
                if vc and (vc.is_playing() or vc.is_paused()):
                    vc.stop()
                self._current_item = None
                self._mode = PlaybackMode.IDLE

        if stopped_connect and self._connect_backend is not None:
            await self._connect_backend.interrupt_from_discord()

        if stopped_connect or stopped_qobuz_track:
            extra = (
                f" (y se retiraron {purged_qobuz} pista(s) de Qobuz en cola)"
                if purged_qobuz
                else ""
            )
            await self._send_to_music_channel(
                content=(
                    f"🔒 El dueño salió del canal de voz; se detuvo la reproducción de **Qobuz**{extra}. "
                    f"Puedes seguir usando `/play` con **YouTube**."
                ),
                fallback_voice_channel=voice_channel,
            )
            # Si había canciones de YouTube en la cola, continuar con ellas automáticamente
            await self._start_next_from_queue()
        elif purged_qobuz > 0:
            await self._send_to_music_channel(
                content=(
                    f"🔒 El dueño salió del canal de voz; se retiraron {purged_qobuz} pista(s) "
                    f"pendientes de **Qobuz** (la música de **YouTube** continúa normalmente)."
                ),
                fallback_voice_channel=voice_channel,
            )

    def _schedule_empty_disconnect(self, guild: discord.Guild) -> None:
        if self._empty_disconnect_task and not self._empty_disconnect_task.done():
            return
        self._empty_disconnect_task = asyncio.create_task(self._empty_disconnect_worker(guild))

    def _cancel_empty_disconnect_timer(self) -> None:
        if self._empty_disconnect_task and not self._empty_disconnect_task.done():
            self._empty_disconnect_task.cancel()
        self._empty_disconnect_task = None

    async def _empty_disconnect_worker(self, guild: discord.Guild) -> None:
        try:
            await asyncio.sleep(EMPTY_CHANNEL_DISCONNECT_SECONDS)
            vc: Optional[discord.VoiceClient] = guild.voice_client  # type: ignore[assignment]
            if vc and vc.is_connected() and vc.channel:
                if not self._has_humans_in_channel(vc.channel):
                    logger.info("Canal de voz vacío tras %.0fs; desconectando.", EMPTY_CHANNEL_DISCONNECT_SECONDS)
                    await self.disconnect_voice(guild)
        except asyncio.CancelledError:
            pass

    # =========================================================================
    # Utilidades Internas (FFmpeg y Mensajería)
    # =========================================================================

    def _create_ffmpeg_source(
        self,
        *,
        url: str,
        position_ms: int = 0,
        volume_float: float = 0.80,
    ) -> discord.PCMVolumeTransformer[discord.FFmpegPCMAudio]:
        before_parts = [
            "-nostdin",
            "-reconnect 1",
            "-reconnect_streamed 1",
            "-reconnect_delay_max 5",
        ]
        if position_ms > 0:
            before_parts.append(f"-ss {position_ms / 1000.0:.3f}")

        pcm = discord.FFmpegPCMAudio(
            url,
            executable=self._settings.ffmpeg_path,
            before_options=" ".join(before_parts),
            options="-vn",
        )
        return discord.PCMVolumeTransformer(pcm, volume=volume_float)

    async def _send_to_music_channel(
        self,
        *,
        content: Optional[str] = None,
        embed: Optional[discord.Embed] = None,
        fallback_voice_channel: Optional[discord.abc.Connectable] = None,
    ) -> None:
        target: Optional[discord.abc.Messageable] = self._last_text_channel
        if target is None and isinstance(fallback_voice_channel, discord.abc.Messageable):
            target = fallback_voice_channel

        if target is None:
            return

        try:
            await target.send(content=content, embed=embed)
        except Exception as exc:
            logger.debug("No se pudo enviar mensaje al canal de texto: %s", exc)
