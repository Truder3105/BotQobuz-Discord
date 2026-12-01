"""
Comandos Slash de música y eventos de canal de voz (`MusicCog`).

Incluye:
- `/play` — Reproducción libre desde YouTube para todo el servidor.
- `/playqobuz` — Búsqueda Hi-Res/FLAC en Qobuz con autocompletado (cuando el dueño está presente).
- `/join`, `/leave` — Control de conexión al canal de voz.
- `/pause`, `/resume`, `/skip`, `/stop` — Controles de reproducción unificados.
- `/queue`, `/nowplaying`, `/qobuzstatus` — Estado, cola y diagnóstico de sesión Qobuz Connect.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

import discord
from discord import app_commands
from discord.ext import commands
from qobuz_proxy.app import QobuzProxy

from bot.audio_manager import AudioManager, PlaybackMode, QueueItem
from bot.now_playing import (
    TrackOrigin,
    build_now_playing_embed,
    build_queue_list_embed,
    build_queued_embed,
    format_duration,
)
from bot.youtube_source import YouTubeAuthRequiredError

if TYPE_CHECKING:
    from bot.qobuz_cloud_connect import QobuzCloudAutoRegistrar

logger = logging.getLogger(__name__)


def _member_voice_channel(
    interaction: discord.Interaction,
) -> Optional[discord.VoiceChannel | discord.StageChannel]:
    if isinstance(interaction.user, discord.Member) and interaction.user.voice:
        return interaction.user.voice.channel
    return None


class MusicCog(commands.Cog):
    """Cog principal con Slash Commands híbridos Qobuz + YouTube."""

    def __init__(
        self,
        bot: commands.Bot,
        audio_manager: AudioManager,
        qobuz_app: QobuzProxy,
        cloud_registrar: Optional["QobuzCloudAutoRegistrar"] = None,
    ) -> None:
        self.bot = bot
        self.audio = audio_manager
        self.qobuz_app = qobuz_app
        self.cloud_registrar = cloud_registrar

    # =========================================================================
    # Listeners de Eventos de Voz
    # =========================================================================

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        await self.audio.handle_voice_state_update(member, before, after)

    # =========================================================================
    # /play (YouTube — Uso libre para cualquier miembro del servidor)
    # =========================================================================

    @app_commands.command(
        name="play",
        description="Reproduce o añade una canción desde YouTube (disponible para todos).",
    )
    @app_commands.describe(busqueda="Nombre de la canción, artista o enlace de YouTube")
    async def play(self, interaction: discord.Interaction, busqueda: str) -> None:
        voice_channel = _member_voice_channel(interaction)
        if voice_channel is None:
            await interaction.response.send_message(
                "🔊 Debes conectarte a un canal de voz antes de usar `/play`.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        self.audio.remember_text_channel(interaction.channel)  # type: ignore[arg-type]

        try:
            yt_track = await self.audio.youtube_service.search_or_extract(busqueda)
        except YouTubeAuthRequiredError:
            await interaction.followup.send(
                "⚠️ **YouTube bloqueó la IP de este servidor en la nube (verificación anti-bot).**\n"
                "Para habilitar `/play` 24/7 en hosting cloud, sube tus cookies de YouTube como "
                "`data/youtube_cookies.txt` en la pestaña **Archivos** *(no hace falta reiniciar)*, "
                "o usa `/playqobuz` mientras el dueño esté en el canal."
            )
            return
        except Exception as exc:
            logger.exception("Error inesperado en /play (%s): %s", busqueda, exc)
            await interaction.followup.send(
                f"❌ Ocurrió un error al consultar YouTube: `{exc}`"
            )
            return

        if yt_track is None:
            await interaction.followup.send(
                f"❌ No encontré resultados reproducibles en YouTube para: `{busqueda}`."
            )
            return

        item = QueueItem.from_youtube(
            yt_track,
            requester_name=interaction.user.display_name,
            requester_id=interaction.user.id,
        )

        started_now, pos = await self.audio.enqueue_and_play(
            item=item,
            voice_channel=voice_channel,
            text_channel=interaction.channel,  # type: ignore[arg-type]
        )

        if started_now:
            await interaction.followup.send(
                f"🔴 Reproduciendo desde **YouTube** en **{voice_channel.name}**: "
                f"**{item.title}** — {item.artist} (`{format_duration(item.duration_ms)}`)"
            )
        else:
            note = ""
            if self.audio.mode == PlaybackMode.QOBUZ_CONNECT:
                note = "\n*(Sonará en cuanto finalice la sesión en vivo de Qobuz Connect)*"
            embed = build_queued_embed(
                origin=TrackOrigin.YOUTUBE,
                title=item.title,
                artist=item.artist,
                duration_ms=item.duration_ms,
                position_in_queue=pos,
                artwork_url=item.artwork_url,
                external_url=item.external_url,
                requested_by=item.requested_by_name,
            )
            await interaction.followup.send(content=note or None, embed=embed)

    # =========================================================================
    # /playqobuz (Catálogo Qobuz — Requiere presencia del dueño en el canal)
    # =========================================================================

    @app_commands.command(
        name="playqobuz",
        description="Reproduce desde Qobuz en alta calidad (requiere que el dueño esté en el canal de voz).",
    )
    @app_commands.describe(busqueda="Canción, artista o enlace de Qobuz")
    async def playqobuz(self, interaction: discord.Interaction, busqueda: str) -> None:
        if not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "Este comando solo puede usarse dentro de un servidor.",
                ephemeral=True,
            )
            return

        voice_channel = _member_voice_channel(interaction)
        allowed, reason = self.audio.check_playqobuz_permission(interaction.user, voice_channel)
        if not allowed or voice_channel is None:
            await interaction.response.send_message(reason, ephemeral=True)
            return

        await interaction.response.defer()
        self.audio.remember_text_channel(interaction.channel)  # type: ignore[arg-type]

        try:
            qb_track = await self.audio.qobuz_catalog.search_track(busqueda)
        except Exception as exc:
            logger.error("Error consultando Qobuz en /playqobuz: %s", exc)
            await interaction.followup.send(
                f"❌ No se pudo consultar Qobuz: `{exc}`"
            )
            return

        if qb_track is None:
            await interaction.followup.send(
                f"❌ No encontré resultados en el catálogo de **Qobuz** para: `{busqueda}`."
            )
            return

        item = QueueItem.from_qobuz(
            qb_track,
            requester_name=interaction.user.display_name,
            requester_id=interaction.user.id,
        )

        started_now, pos = await self.audio.enqueue_and_play(
            item=item,
            voice_channel=voice_channel,
            text_channel=interaction.channel,  # type: ignore[arg-type]
        )

        if started_now:
            await interaction.followup.send(
                f"💠 Reproduciendo desde **Qobuz** en **{voice_channel.name}**: "
                f"**{item.title}** — {item.artist} (`{format_duration(item.duration_ms)}`)"
            )
        else:
            embed = build_queued_embed(
                origin=TrackOrigin.QOBUZ_SEARCH,
                title=item.title,
                artist=item.artist,
                duration_ms=item.duration_ms,
                position_in_queue=pos,
                artwork_url=item.artwork_url,
                external_url=item.external_url,
                requested_by=item.requested_by_name,
            )
            await interaction.followup.send(embed=embed)

    @playqobuz.autocomplete("busqueda")
    async def playqobuz_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        """Sugiere pistas reales del catálogo de Qobuz mientras se escribe."""
        if len(current.strip()) < 3 or not isinstance(interaction.user, discord.Member):
            return []
        voice_channel = _member_voice_channel(interaction)
        allowed, _ = self.audio.check_playqobuz_permission(interaction.user, voice_channel)
        if not allowed:
            return []

        try:
            tracks = await self.audio.qobuz_catalog.search_tracks(current, limit=5)
        except Exception:
            return []

        choices: list[app_commands.Choice[str]] = []
        for t in tracks:
            tag = "Hi-Res" if t.hires else "CD"
            label = f"{t.title} — {t.artist} [{tag}]"
            choices.append(app_commands.Choice(name=label[:100], value=t.track_id))
        return choices

    # =========================================================================
    # /join y /leave
    # =========================================================================

    @app_commands.command(
        name="join",
        description="Conecta el bot a tu canal de voz actual.",
    )
    async def join(self, interaction: discord.Interaction) -> None:
        voice_channel = _member_voice_channel(interaction)
        if voice_channel is None:
            await interaction.response.send_message(
                "🔊 Únete primero a un canal de voz.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        self.audio.remember_text_channel(interaction.channel)  # type: ignore[arg-type]
        await self.audio.ensure_voice_connected(voice_channel)

        connect_hint = ""
        if interaction.user.id == self.audio.settings.owner_discord_id:
            connect_hint = (
                f"\n📱 También puedes elegir **`{self.audio.settings.qobuz_connect_name}`** "
                f"en tu app de Qobuz (Qobuz Connect) para transmitir en tiempo real."
            )
        await interaction.followup.send(
            f"✅ Conectado a **{voice_channel.name}**.{connect_hint}"
        )

    @app_commands.command(
        name="leave",
        description="Detiene la música y desconecta el bot del canal de voz.",
    )
    async def leave(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Este comando solo funciona en un servidor.",
                ephemeral=True,
            )
            return

        ok, msg = await self.audio.disconnect_voice(interaction.guild)
        await interaction.response.send_message(msg, ephemeral=not ok)

    # =========================================================================
    # /pause, /resume, /skip, /stop
    # =========================================================================

    @app_commands.command(name="pause", description="Pausa la canción actual.")
    async def pause(self, interaction: discord.Interaction) -> None:
        ok, msg = await self.audio.pause_playback()
        await interaction.response.send_message(msg, ephemeral=not ok)

    @app_commands.command(name="resume", description="Reanuda la canción en pausa.")
    async def resume(self, interaction: discord.Interaction) -> None:
        ok, msg = await self.audio.resume_playback()
        await interaction.response.send_message(msg, ephemeral=not ok)

    @app_commands.command(name="skip", description="Salta a la siguiente canción.")
    async def skip(self, interaction: discord.Interaction) -> None:
        if not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Solo disponible en servidor.", ephemeral=True)
            return
        await interaction.response.defer()
        ok, msg = await self.audio.skip_playback(interaction.user)
        await interaction.followup.send(msg, ephemeral=not ok)

    @app_commands.command(name="stop", description="Detiene la música y vacía la cola.")
    async def stop(self, interaction: discord.Interaction) -> None:
        member = interaction.user if isinstance(interaction.user, discord.Member) else None
        ok, msg = await self.audio.stop_all(member)
        await interaction.response.send_message(msg, ephemeral=not ok)

    # =========================================================================
    # /nowplaying, /queue y /qobuzstatus
    # =========================================================================

    @app_commands.command(
        name="nowplaying",
        description="Muestra la canción que está sonando ahora y su progreso.",
    )
    async def nowplaying(self, interaction: discord.Interaction) -> None:
        snap = await self.audio.get_now_playing_snapshot()
        if snap is None:
            await interaction.response.send_message(
                "🔇 No hay ninguna canción sonando en este momento.",
                ephemeral=True,
            )
            return

        embed = build_now_playing_embed(
            origin=snap.origin,
            title=snap.title,
            artist=snap.artist,
            album=snap.album,
            duration_ms=snap.duration_ms,
            position_ms=snap.position_ms,
            artwork_url=snap.artwork_url,
            external_url=snap.external_url,
            quality_label=snap.quality_label,
            requested_by=snap.requested_by,
            paused=snap.paused,
            show_progress=True,
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(
        name="queue",
        description="Muestra la cola de reproducción actual (YouTube y Qobuz).",
    )
    async def queue(self, interaction: discord.Interaction) -> None:
        current_summary, items = self.audio.get_queue_view()
        embed = build_queue_list_embed(current_summary=current_summary, items=items)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(
        name="qobuzstatus",
        description="Muestra el estado de Qobuz Connect, sesión OAuth y presencia del dueño.",
    )
    async def qobuzstatus(self, interaction: discord.Interaction) -> None:
        auth_ok = self.audio.qobuz_catalog.is_authenticated
        owner_ch = self.audio.find_owner_voice_channel()
        speakers = self.qobuz_app._speakers
        speaker_ready = bool(speakers and speakers[0]._is_running)
        cloud_ws_ok = bool(
            speakers
            and speakers[0]._ws_manager is not None
            and speakers[0]._ws_manager.is_connected
        )

        embed = discord.Embed(
            title="🎛️ Estado de BotQobuz",
            color=discord.Color.green() if (auth_ok and cloud_ws_ok) else discord.Color.orange(),
        )
        embed.add_field(
            name="Cuenta Qobuz (OAuth)",
            value="✅ Conectada" if auth_ok else f"⚠️ Pendiente (`http://localhost:{self.audio.settings.webui_port}`)",
            inline=True,
        )
        embed.add_field(
            name="Qobuz Connect (Cloud + LAN)",
            value=(
                f"☁️ Conectado en la nube como **`{self.audio.settings.qobuz_connect_name}`**"
                if cloud_ws_ok
                else (
                    f"📡 Activo en LAN como **`{self.audio.settings.qobuz_connect_name}`**"
                    if speaker_ready
                    else "⏳ Esperando inicio de sesión OAuth"
                )
            ),
            inline=True,
        )
        embed.add_field(
            name="Presencia del Dueño",
            value=f"🟢 En **{owner_ch.name}**" if owner_ch else "⚪ No conectado a voz",
            inline=True,
        )
        embed.add_field(
            name="Modo Actual",
            value=f"`{self.audio.mode.value}`",
            inline=True,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)
