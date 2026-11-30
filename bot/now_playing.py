"""
Generación de tarjetas Embed ("Now Playing" y Cola) y actualización de presencia.

Muestra claramente el origen de cada canción (`🟦 Qobuz Connect`, `💠 Qobuz` o `🔴 YouTube`),
la carátula, calidad de audio y barra de progreso visual.
"""

from __future__ import annotations

from enum import Enum
from typing import Optional, Sequence

import discord


class TrackOrigin(str, Enum):
    """Origen de reproducción de una pista."""

    QOBUZ_CONNECT = "qobuz_connect"
    QOBUZ_SEARCH = "qobuz_search"
    YOUTUBE = "youtube"

    @property
    def badge(self) -> str:
        if self == TrackOrigin.QOBUZ_CONNECT:
            return "🟦 Qobuz Connect (En vivo)"
        if self == TrackOrigin.QOBUZ_SEARCH:
            return "💠 Qobuz"
        return "🔴 YouTube"

    @property
    def short_badge(self) -> str:
        if self == TrackOrigin.QOBUZ_CONNECT:
            return "🟦"
        if self == TrackOrigin.QOBUZ_SEARCH:
            return "💠"
        return "🔴"

    @property
    def color(self) -> discord.Color:
        if self == TrackOrigin.QOBUZ_CONNECT:
            return discord.Color.from_rgb(0, 112, 243)
        if self == TrackOrigin.QOBUZ_SEARCH:
            return discord.Color.from_rgb(38, 166, 254)
        return discord.Color.from_rgb(255, 45, 45)


def format_duration(ms: int) -> str:
    """Formatea milisegundos como `M:SS` o `H:MM:SS`."""
    if ms <= 0:
        return "En vivo"
    total_seconds = max(0, int(ms // 1000))
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def build_progress_bar(position_ms: int, duration_ms: int, width: int = 16) -> str:
    """Construye una barra de progreso de texto con indicador posición/duración."""
    if duration_ms <= 0:
        return f"`{format_duration(position_ms)}`"
    clamped = max(0, min(position_ms, duration_ms))
    ratio = clamped / duration_ms
    pointer = min(width - 1, int(round(ratio * (width - 1))))
    bar = "─" * pointer + "🔘" + "─" * (width - 1 - pointer)
    return f"`{format_duration(clamped)}` {bar} `{format_duration(duration_ms)}`"


def build_now_playing_embed(
    *,
    origin: TrackOrigin,
    title: str,
    artist: str,
    album: str = "",
    duration_ms: int = 0,
    position_ms: int = 0,
    artwork_url: str = "",
    external_url: str = "",
    quality_label: str = "",
    requested_by: str = "",
    paused: bool = False,
    show_progress: bool = False,
) -> discord.Embed:
    """Construye el Embed enriquecido para anunciar o consultar la pista actual."""
    state_prefix = "⏸️ En pausa" if paused else "🎶 Sonando ahora"
    embed = discord.Embed(
        title=title[:256] or "Pista desconocida",
        url=external_url or None,
        color=origin.color,
    )
    embed.set_author(name=f"{state_prefix} • {origin.badge}")

    desc_lines: list[str] = []
    if artist:
        desc_lines.append(f"**Artista:** {artist}")
    if album:
        desc_lines.append(f"**Álbum:** {album}")
    if show_progress and duration_ms > 0:
        desc_lines.append(f"\n{build_progress_bar(position_ms, duration_ms)}")
    elif duration_ms > 0:
        desc_lines.append(f"**Duración:** `{format_duration(duration_ms)}`")

    embed.description = "\n".join(desc_lines)

    if quality_label:
        embed.add_field(name="Calidad", value=f"`{quality_label}`", inline=True)
    if requested_by:
        embed.add_field(name="Solicitado por", value=requested_by, inline=True)

    if artwork_url:
        embed.set_thumbnail(url=artwork_url)

    return embed


def build_queued_embed(
    *,
    origin: TrackOrigin,
    title: str,
    artist: str,
    duration_ms: int,
    position_in_queue: int,
    artwork_url: str = "",
    external_url: str = "",
    requested_by: str = "",
) -> discord.Embed:
    """Construye un Embed compacto al añadir una pista a la cola."""
    embed = discord.Embed(
        title=title[:256],
        url=external_url or None,
        description=f"**{artist}** • `{format_duration(duration_ms)}`",
        color=origin.color,
    )
    embed.set_author(name=f"➕ Añadida a la cola (#{position_in_queue}) • {origin.badge}")
    if artwork_url:
        embed.set_thumbnail(url=artwork_url)
    if requested_by:
        embed.set_footer(text=f"Solicitado por {requested_by}")
    return embed


def build_queue_list_embed(
    *,
    current_summary: Optional[str],
    items: Sequence[tuple[TrackOrigin, str, str, int, str]],
) -> discord.Embed:
    """
    Construye el Embed de `/queue`.

    Cada tupla en `items` es `(origin, title, artist, duration_ms, requested_by)`.
    """
    embed = discord.Embed(
        title="📜 Cola de Reproducción",
        color=discord.Color.blurple(),
    )
    lines: list[str] = []
    if current_summary:
        lines.append(f"**Sonando ahora:**\n{current_summary}\n")

    if not items:
        lines.append("*No hay más canciones en espera.*")
    else:
        lines.append("**Siguientes pistas:**")
        for idx, (origin, title, artist, dur_ms, req_by) in enumerate(items[:15], start=1):
            lines.append(
                f"`{idx}.` {origin.short_badge} **{title}** — {artist} "
                f"(`{format_duration(dur_ms)}`) • *{req_by}*"
            )
        remaining = len(items) - 15
        if remaining > 0:
            lines.append(f"\n*...y {remaining} pista(s) más en cola.*")

    embed.description = "\n".join(lines)
    return embed


async def update_bot_listening_activity(
    bot: discord.Client,
    title: Optional[str] = None,
    artist: Optional[str] = None,
) -> None:
    """Actualiza la presencia del bot a 'Escuchando Canción – Artista' o la limpia."""
    if not bot.is_ready():
        return
    try:
        if title:
            label = f"{title} – {artist}" if artist else title
            activity = discord.Activity(
                type=discord.ActivityType.listening,
                name=label[:128],
            )
            await bot.change_presence(activity=activity)
        else:
            await bot.change_presence(activity=None)
    except Exception:
        # Evitar que un fallo puntual de gateway interrumpa el flujo de audio
        pass
