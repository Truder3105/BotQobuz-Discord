"""
Punto de entrada unificado de BotQobuz.

Levanta dentro de un mismo bucle `asyncio`:
1. Panel Web OAuth (`http://localhost:8689`) y receptor mDNS de **Qobuz Connect**.
2. Bot de Discord con Slash Commands (`/play`, `/playqobuz`, `/nowplaying`, etc.) y voz **DAVE E2EE**.

Modos de ejecución por CLI:
- `python -m bot.main`            -> Ejecución completa (Discord + Qobuz Connect + YouTube)
- `python -m bot.main --auth-only` -> Levanta solo el panel web `:8689` para iniciar sesión en Qobuz
- `python -m bot.main --check`     -> Verifica dependencias, FFmpeg y soporte DAVE E2EE sin conectarse
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from typing import Optional

# Importar bot.config SIEMPRE antes que qobuz_proxy para fijar QOBUZPROXY_DATA_DIR=./data
from bot.config import BotSettings, SettingsError

import discord
from discord.ext import commands
from qobuz_proxy.app import QobuzProxy
from qobuz_proxy.config import (
    Config,
    DeviceConfig,
    LoggingConfig,
    QobuzConfig,
    ServerConfig,
    SpeakerConfig,
    _assign_ports,
    generate_speaker_uuid,
)

from bot.audio_manager import AudioManager
from bot.cogs.music import MusicCog
from bot.discord_backend import DiscordVoiceBackend, register_discord_backend
from bot.qobuz_cloud_connect import QobuzCloudAutoRegistrar
from bot.qobuz_search import QobuzCatalogService
from bot.youtube_source import YouTubeSourceService

logger = logging.getLogger("bot.main")


def configure_logging(level_name: str) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    # Reducir verbosidad interna de librerías de red
    logging.getLogger("discord.player").setLevel(logging.WARNING)
    logging.getLogger("zeroconf").setLevel(logging.WARNING)


def build_qobuz_proxy_app(settings: BotSettings) -> QobuzProxy:
    """Construye la aplicación `QobuzProxy` apuntando al backend `discord`."""
    register_discord_backend()

    speaker_uuid = generate_speaker_uuid(settings.qobuz_connect_name)
    speaker_cfg = SpeakerConfig(
        name=settings.qobuz_connect_name,
        uuid=speaker_uuid,
        device_type=settings.qobuz_device_type,
        backend_type="discord",
        max_quality=settings.qobuz_max_quality,
        http_port=0,
        bind_address=settings.webui_bind_address,
    )
    _assign_ports([speaker_cfg], webui_port=settings.webui_port)

    qp_config = Config(
        qobuz=QobuzConfig(max_quality=settings.qobuz_max_quality),
        device=DeviceConfig(
            name=settings.qobuz_connect_name,
            uuid=speaker_uuid,
            device_type=settings.qobuz_device_type,
        ),
        server=ServerConfig(
            http_port=settings.webui_port,
            bind_address=settings.webui_bind_address,
        ),
        logging=LoggingConfig(level=settings.log_level),
        speakers=[speaker_cfg],
        config_path=None,
    )
    return QobuzProxy(qp_config)


class HybridQobuzDiscordBot(commands.Bot):
    """Cliente principal de Discord integrado con `QobuzProxy` y `AudioManager`."""

    def __init__(self, settings: BotSettings) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        intents.voice_states = True

        super().__init__(
            command_prefix="!",
            intents=intents,
            help_command=None,
        )
        self.settings = settings
        self.qobuz_app = build_qobuz_proxy_app(settings)
        self.cloud_registrar: Optional[QobuzCloudAutoRegistrar] = (
            QobuzCloudAutoRegistrar(self.qobuz_app) if settings.qobuz_cloud_connect else None
        )

        self.qobuz_catalog = QobuzCatalogService(
            api_client_getter=lambda: self.qobuz_app._api_client,
            max_quality=settings.qobuz_max_quality,
        )
        self.youtube_service = YouTubeSourceService(cookies_file=settings.youtube_cookies_file)

        self.audio_manager = AudioManager(
            bot=self,
            settings=settings,
            qobuz_catalog=self.qobuz_catalog,
            youtube_service=self.youtube_service,
            connect_player_getter=self._get_active_qobuz_player,
        )
        DiscordVoiceBackend.bind_audio_manager(self.audio_manager)

    def _get_active_qobuz_player(self):
        if self.qobuz_app._speakers:
            return self.qobuz_app._speakers[0]._player
        return None

    async def setup_hook(self) -> None:
        """Arranca Qobuz Connect + Panel OAuth, registra en Qobuz Cloud y sincroniza Slash Commands."""
        await self.qobuz_app.start()
        logger.info(
            "Panel Web OAuth de Qobuz disponible en: http://localhost:%d",
            self.settings.webui_port,
        )
        if self.cloud_registrar is not None:
            await self.cloud_registrar.start()

        await self.add_cog(
            MusicCog(self, self.audio_manager, self.qobuz_app, self.cloud_registrar)
        )

        if self.settings.discord_guild_id:
            guild_obj = discord.Object(id=self.settings.discord_guild_id)
            self.tree.copy_global_to(guild=guild_obj)
            synced = await self.tree.sync(guild=guild_obj)
            logger.info(
                "Sincronizados %d Slash Commands instantáneamente en el servidor %d",
                len(synced),
                self.settings.discord_guild_id,
            )
        else:
            synced = await self.tree.sync()
            logger.info("Sincronizados %d Slash Commands globales", len(synced))

    async def on_ready(self) -> None:
        if self.user:
            logger.info("Bot conectado en Discord como %s (ID: %d)", self.user, self.user.id)
        if not self.qobuz_catalog.is_authenticated:
            logger.warning(
                "Aún no has iniciado sesión en Qobuz. Abre http://localhost:%d para vincular tu cuenta.",
                self.settings.webui_port,
            )

    async def close(self) -> None:
        logger.info("Cerrando BotQobuz de forma ordenada...")
        try:
            await self.audio_manager.stop_all()
        except Exception as exc:
            logger.debug("Error deteniendo AudioManager al cerrar: %s", exc)
        if self.cloud_registrar is not None:
            try:
                await self.cloud_registrar.stop()
            except Exception as exc:
                logger.debug("Error deteniendo QobuzCloudAutoRegistrar: %s", exc)
        try:
            await self.qobuz_app.stop()
        except Exception as exc:
            logger.debug("Error deteniendo QobuzProxy al cerrar: %s", exc)
        await super().close()


def run_environment_check(settings: BotSettings) -> int:
    """Verifica todos los componentes críticos de voz, cifrado DAVE, FFmpeg y Qobuz."""
    import subprocess

    import davey
    import nacl
    import qobuz_proxy
    import yt_dlp

    print("=== Diagnóstico de Entorno BotQobuz ===")
    print(f"Python         : {sys.version.split()[0]}")
    print(f"discord.py     : {discord.__version__}")
    print(f"davey (DAVE)   : {getattr(davey, '__version__', 'instalado')}")
    print(f"PyNaCl         : {nacl.__version__}")
    print(f"qobuz-proxy    : {qobuz_proxy.__version__}")
    print(f"yt-dlp         : {yt_dlp.version.__version__}")
    print(f"Datos OAuth    : {settings.data_dir}")
    print(f"FFmpeg ruta    : {settings.ffmpeg_path}")

    try:
        proc = subprocess.run(
            [settings.ffmpeg_path, "-version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        first_line = proc.stdout.splitlines()[0] if proc.stdout else "OK"
        print(f"FFmpeg versión : {first_line}")
    except Exception as exc:
        print(f"ERROR FFmpeg   : No se pudo ejecutar ({exc})")
        return 1

    print("Estado         : LISTO (Todos los módulos cargados correctamente)")
    return 0


async def run_auth_only_mode(settings: BotSettings) -> None:
    """Levanta únicamente el servidor web `:8689` para autenticar Qobuz por OAuth."""
    qobuz_app = build_qobuz_proxy_app(settings)
    registrar = QobuzCloudAutoRegistrar(qobuz_app) if settings.qobuz_cloud_connect else None
    await qobuz_app.start()
    if registrar is not None:
        await registrar.start()
    logger.info(
        "Modo solo autenticación activo. Abre http://localhost:%d en tu navegador (Ctrl+C para salir).",
        settings.webui_port,
    )
    stop_event = asyncio.Event()
    try:
        await stop_event.wait()
    except asyncio.CancelledError:
        pass
    finally:
        if registrar is not None:
            await registrar.stop()
        await qobuz_app.stop()


async def async_main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="BotQobuz — Discord Bot con Qobuz Connect + YouTube")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Ejecuta autodiagnóstico de dependencias (DAVE, PyNaCl, FFmpeg, Qobuz, yt-dlp) y termina.",
    )
    parser.add_argument(
        "--auth-only",
        action="store_true",
        help="Inicia únicamente el panel web OAuth de Qobuz en http://localhost:8689.",
    )
    args = parser.parse_args(argv)

    try:
        settings = BotSettings.from_env()
    except SettingsError as exc:
        print(f"[Error de Configuración] {exc}", file=sys.stderr)
        return 2

    configure_logging(settings.log_level)

    if args.check:
        return run_environment_check(settings)

    if args.auth_only:
        await run_auth_only_mode(settings)
        return 0

    try:
        settings.validate_for_discord()
    except SettingsError as exc:
        logger.error("%s", exc)
        return 2

    bot = HybridQobuzDiscordBot(settings)
    async with bot:
        await bot.start(settings.discord_bot_token)
    return 0


def cli_main() -> None:
    try:
        exit_code = asyncio.run(async_main())
    except KeyboardInterrupt:
        exit_code = 0
    raise SystemExit(exit_code)


if __name__ == "__main__":
    cli_main()
