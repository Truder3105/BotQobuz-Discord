"""
Implementación de `AudioBackend` de `qobuz-proxy` conectada a Discord Voice.

Actúa como puente directo entre una sesión activa de **Qobuz Connect** (controlada
desde la app móvil o de escritorio de Qobuz) y el coordinador `AudioManager` del bot,
soportando Play, Pause, Resume, Seek por HTTP Range (`-ss`), Volumen en vivo y
detención automática si el dueño abandona el canal de voz.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Optional

from qobuz_proxy.backends import (
    AudioBackend,
    BackendInfo,
    BackendRegistry,
    BackendTrackMetadata,
    PlaybackState,
)

if TYPE_CHECKING:
    from bot.audio_manager import AudioManager

logger = logging.getLogger(__name__)


class DiscordVoiceBackend(AudioBackend):
    """Backend de salida de audio de Qobuz Connect hacia un canal de voz de Discord."""

    _shared_audio_manager: Optional["AudioManager"] = None

    @classmethod
    def bind_audio_manager(cls, manager: "AudioManager") -> None:
        """Asocia la instancia global de `AudioManager` usada al instanciar el altavoz."""
        cls._shared_audio_manager = manager

    def __init__(
        self,
        name: str = "Discord Voice Backend",
        audio_manager: Optional["AudioManager"] = None,
    ) -> None:
        super().__init__(name=name)
        self._audio_manager: Optional["AudioManager"] = audio_manager or self._shared_audio_manager
        self._volume: int = 80
        self._current_url: Optional[str] = None
        self._current_metadata: Optional[BackendTrackMetadata] = None
        self._base_position_ms: int = 0
        self._play_started_monotonic: float = 0.0
        self._needs_restart_on_resume: bool = False
        self._stream_generation: int = 0

        if self._audio_manager is not None:
            self._audio_manager.register_connect_backend(self)

    def set_audio_manager(self, manager: "AudioManager") -> None:
        """Inyecta explícitamente el `AudioManager` (útil en tests)."""
        self._audio_manager = manager
        manager.register_connect_backend(self)

    # =========================================================================
    # Ciclo de vida
    # =========================================================================

    async def connect(self) -> bool:
        """Marca el backend como listo para aceptar sesiones de Qobuz Connect."""
        self._is_connected = True
        logger.info("[%s] Backend Discord listo para Qobuz Connect", self.name)
        return True

    async def disconnect(self) -> None:
        """Libera recursos y detiene cualquier stream activo de Qobuz Connect."""
        self._stream_generation += 1
        if self._audio_manager is not None:
            await self._audio_manager.stop_qobuz_connect(changing_track=False)
        self._is_connected = False
        self._current_url = None
        self._current_metadata = None
        self._base_position_ms = 0
        self._needs_restart_on_resume = False
        self._notify_state_change(PlaybackState.STOPPED)
        logger.info("[%s] Backend Discord desconectado", self.name)

    # =========================================================================
    # Control de reproducción desde Qobuz Connect
    # =========================================================================

    async def play(self, url: str, metadata: BackendTrackMetadata) -> None:
        """Inicia la transmisión de una pista recibida desde Qobuz Connect."""
        if self._audio_manager is None:
            raise RuntimeError("DiscordVoiceBackend no tiene un AudioManager asociado")

        self._stream_generation += 1
        gen = self._stream_generation

        self._current_url = url
        self._current_metadata = metadata
        self._base_position_ms = 0
        self._needs_restart_on_resume = False

        started = await self._audio_manager.play_qobuz_connect_stream(
            url=url,
            metadata=metadata,
            position_ms=0,
            volume=self._volume,
            send_embed=True,
            on_natural_end=lambda g=gen: self._on_ffmpeg_natural_end(g),
            on_error=lambda err, g=gen: self._on_ffmpeg_error(g, err),
        )

        if not started:
            logger.warning(
                "[%s] No se pudo iniciar Qobuz Connect: el dueño no está en un canal de voz.",
                self.name,
            )
            self._notify_state_change(PlaybackState.STOPPED)
            asyncio.create_task(self._deferred_interrupt(0))
            return

        self._play_started_monotonic = time.monotonic()
        self._notify_state_change(PlaybackState.PLAYING)

    async def _deferred_interrupt(self, position_ms: int) -> None:
        """Notifica interrupción a `QobuzPlayer` tras liberar su lock interno."""
        await asyncio.sleep(0.05)
        self._notify_playback_interrupted(position_ms)

    async def pause(self) -> None:
        """Pausa la reproducción actual manteniendo la posición."""
        if self._state != PlaybackState.PLAYING:
            return

        self._base_position_ms = await self.get_position()
        if self._audio_manager is not None:
            await self._audio_manager.pause_qobuz_connect()
        self._notify_state_change(PlaybackState.PAUSED)

    async def resume(self) -> bool:
        """Reanuda la reproducción pausada."""
        if self._audio_manager is None:
            return False

        if self._needs_restart_on_resume:
            if not self._current_url or not self._current_metadata:
                return False
            self._stream_generation += 1
            gen = self._stream_generation
            started = await self._audio_manager.play_qobuz_connect_stream(
                url=self._current_url,
                metadata=self._current_metadata,
                position_ms=self._base_position_ms,
                volume=self._volume,
                send_embed=False,
                on_natural_end=lambda g=gen: self._on_ffmpeg_natural_end(g),
                on_error=lambda err, g=gen: self._on_ffmpeg_error(g, err),
            )
            if not started:
                return False
            self._needs_restart_on_resume = False
        else:
            resumed = await self._audio_manager.resume_qobuz_connect()
            if not resumed:
                return False

        self._play_started_monotonic = time.monotonic()
        self._notify_state_change(PlaybackState.PLAYING)
        return True

    async def stop(self, *, next_track_id: Optional[str] = None) -> None:
        """Detiene el audio actual (conservando canal si va a cargar la siguiente pista)."""
        self._stream_generation += 1
        self._base_position_ms = 0
        self._needs_restart_on_resume = False
        if next_track_id is None:
            self._current_url = None
            self._current_metadata = None

        if self._audio_manager is not None:
            await self._audio_manager.stop_qobuz_connect(changing_track=next_track_id is not None)

        self._notify_state_change(PlaybackState.STOPPED)

    # =========================================================================
    # Posición y Seek
    # =========================================================================

    async def seek(self, position_ms: int) -> None:
        """Salta a una posición en milisegundos re-lanzando FFmpeg con `-ss`."""
        target_ms = max(0, int(position_ms))
        self._base_position_ms = target_ms

        if self._state == PlaybackState.PAUSED:
            # Si está en pausa, recordamos la posición para aplicarla al reanudar
            self._needs_restart_on_resume = True
            self._notify_position_update(target_ms)
            return

        if not self._current_url or not self._current_metadata or self._audio_manager is None:
            return

        self._stream_generation += 1
        gen = self._stream_generation

        started = await self._audio_manager.play_qobuz_connect_stream(
            url=self._current_url,
            metadata=self._current_metadata,
            position_ms=target_ms,
            volume=self._volume,
            send_embed=False,
            on_natural_end=lambda g=gen: self._on_ffmpeg_natural_end(g),
            on_error=lambda err, g=gen: self._on_ffmpeg_error(g, err),
        )
        if started:
            self._play_started_monotonic = time.monotonic()
            self._notify_state_change(PlaybackState.PLAYING)
            self._notify_position_update(target_ms)

    async def get_position(self) -> int:
        """Devuelve la posición estimada actual en milisegundos."""
        if self._state == PlaybackState.STOPPED:
            return 0

        pos = self._base_position_ms
        if self._state == PlaybackState.PLAYING:
            elapsed_ms = int((time.monotonic() - self._play_started_monotonic) * 1000)
            pos += max(0, elapsed_ms)

        if self._current_metadata and self._current_metadata.duration_ms > 0:
            pos = min(pos, self._current_metadata.duration_ms)

        return pos

    # =========================================================================
    # Volumen y Estado
    # =========================================================================

    async def set_volume(self, level: int) -> None:
        """Ajusta el volumen de salida en Discord (0-100)."""
        clamped = max(0, min(100, int(level)))
        self._volume = clamped
        if self._audio_manager is not None:
            self._audio_manager.set_qobuz_connect_volume(clamped)

    async def get_volume(self) -> int:
        """Devuelve el volumen actual (0-100)."""
        return self._volume

    async def get_state(self) -> PlaybackState:
        """Devuelve el estado actual del backend."""
        return self._state

    def get_info(self) -> BackendInfo:
        """Metadatos descriptivos del backend."""
        return BackendInfo(
            backend_type="discord",
            name=self.name,
            device_id="discord-voice-backend",
            model="Discord Opus DAVE",
            manufacturer="BotQobuz",
        )

    # =========================================================================
    # Eventos desde Discord / FFmpeg hacia Qobuz Connect
    # =========================================================================

    async def interrupt_from_discord(self) -> None:
        """
        Notifica a Qobuz Connect que la reproducción fue detenida desde Discord
        (por ejemplo, porque el dueño salió del canal de voz o se usó `/stop`).
        """
        if self._state not in (PlaybackState.PLAYING, PlaybackState.PAUSED):
            return

        pos = await self.get_position()
        self._stream_generation += 1
        self._base_position_ms = pos
        self._needs_restart_on_resume = False
        self._notify_state_change(PlaybackState.STOPPED)
        self._notify_playback_interrupted(pos)

    def _on_ffmpeg_natural_end(self, generation: int) -> None:
        """Invocado cuando FFmpeg termina la pista de forma natural."""
        if generation != self._stream_generation:
            return
        self._notify_state_change(PlaybackState.STOPPED)
        self._notify_track_ended()

    def _on_ffmpeg_error(self, generation: int, error_msg: str) -> None:
        """Invocado cuando FFmpeg reporta un error de lectura/decodificación."""
        if generation != self._stream_generation:
            return
        logger.error("[%s] Error en stream FFmpeg: %s", self.name, error_msg)
        self._notify_state_change(PlaybackState.ERROR)
        self._notify_playback_error(error_msg)


def register_discord_backend() -> None:
    """Registra el tipo `discord` en el `BackendRegistry` de `qobuz-proxy`."""
    BackendRegistry.register("discord", DiscordVoiceBackend)
