"""
Suite de pruebas automatizadas para BotQobuz.

Verifica:
- Configuración, ruta persistente `data/` de OAuth y autodetección de FFmpeg.
- Parseo de catálogo y fallback de calidades en Qobuz (`qobuz_search.py`).
- Contrato completo de `DiscordVoiceBackend` (play, pause, resume, seek, volumen, fin natural e interrupción).
- Reglas híbridas de `AudioManager` (permisos de `/playqobuz`, protección al salir el dueño, continuidad de YouTube).
- Arranque real del servidor WebUI OAuth de `QobuzProxy` y registro de los 11 Slash Commands en `HybridQobuzDiscordBot`.
"""

from __future__ import annotations

import asyncio
import socket
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from bot.config import DATA_DIR, BotSettings, SettingsError, resolve_ffmpeg_path
from qobuz_proxy.auth import credentials as qp_credentials
from qobuz_proxy.backends import BackendFactory, BackendTrackMetadata, PlaybackState

from bot.audio_manager import AudioManager, PlaybackMode, QueueItem
from bot.discord_backend import DiscordVoiceBackend, register_discord_backend
from bot.main import HybridQobuzDiscordBot, build_qobuz_proxy_app
from bot.now_playing import (
    TrackOrigin,
    build_now_playing_embed,
    build_progress_bar,
    format_duration,
)
from bot.qobuz_search import QobuzCatalogService, QobuzTrackResult
from bot.youtube_source import YouTubeSourceService, YouTubeTrackResult


# ============================================================================
# Helpers & Dobles de Prueba
# ============================================================================


def make_test_settings(**overrides) -> BotSettings:
    defaults = dict(
        discord_bot_token="test-token-real",
        owner_discord_id=999000111,
        discord_guild_id=555666777,
        qobuz_connect_name="TestBotQobuz",
        qobuz_device_type="speaker",
        qobuz_max_quality=6,
        qobuz_allow_others_when_owner_present=True,
        webui_bind_address="127.0.0.1",
        webui_port=18689,
        log_level="warning",
        ffmpeg_path=resolve_ffmpeg_path(),
        data_dir=DATA_DIR,
    )
    defaults.update(overrides)
    return BotSettings(**defaults)


def get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# ============================================================================
# 1. Configuración y Entorno
# ============================================================================


def test_qobuz_proxy_data_dir_points_to_workspace_data() -> None:
    """Garantiza que credentials.json se persista en ./data dentro del proyecto."""
    assert qp_credentials.CACHE_DIR.resolve() == DATA_DIR.resolve()


def test_ffmpeg_resolved_and_exists() -> None:
    ffmpeg = resolve_ffmpeg_path()
    assert "ffmpeg" in ffmpeg.lower()


def test_davey_version_compatible_with_discord_py_voice() -> None:
    """
    discord.py 2.7.x requiere davey 0.1.x (<0.2.0) porque davey 0.2.0 movió la
    derivación de claves MLS a prepare_transition/execute_transition (#10557).
    """
    import davey
    import discord
    import discord.gateway as dg
    import inspect

    gw_src = inspect.getsource(dg.DiscordVoiceWebSocket.received_binary_message)
    if "prepare_transition" not in gw_src:
        assert davey.__version__.startswith("0.1."), (
            f"davey {davey.__version__} es incompatible con discord.py {discord.__version__} "
            f"(causa círculo verde sin sonido). Instala 'davey>=0.1.0,<0.2.0'."
        )


def test_validate_for_discord_rejects_placeholders() -> None:
    bad = make_test_settings(discord_bot_token="tu_token_de_discord_aqui", owner_discord_id=0)
    with pytest.raises(SettingsError):
        bad.validate_for_discord()


# ============================================================================
# 2. Formateo y Now Playing Embeds
# ============================================================================


def test_now_playing_formatting_and_embed() -> None:
    assert format_duration(0) == "En vivo"
    assert format_duration(215_000) == "3:35"
    assert format_duration(3_723_000) == "1:02:03"

    bar = build_progress_bar(60_000, 120_000, width=10)
    assert "1:00" in bar and "2:00" in bar and "🔘" in bar

    embed = build_now_playing_embed(
        origin=TrackOrigin.QOBUZ_CONNECT,
        title="Giorgio by Moroder",
        artist="Daft Punk",
        album="Random Access Memories",
        duration_ms=544_000,
        position_ms=120_000,
        quality_label="FLAC 24-bit / 88.2 kHz",
        requested_by="App Qobuz Connect",
        show_progress=True,
    )
    assert embed.title == "Giorgio by Moroder"
    assert "Qobuz Connect" in (embed.author.name or "")
    assert "Daft Punk" in (embed.description or "")


# ============================================================================
# 3. Búsqueda y Fallback en QobuzCatalogService
# ============================================================================


async def test_qobuz_catalog_search_and_url_fallback() -> None:
    fake_client = MagicMock()
    fake_client.app_id = "12345"
    fake_client.user_auth_token = "valid-oauth-token"
    fake_client._request_signed = AsyncMock(
        return_value={
            "tracks": {
                "items": [
                    {
                        "id": 77889900,
                        "title": "Instant Crush",
                        "version": "Album Version",
                        "duration": 337,
                        "streamable": True,
                        "hires_streamable": True,
                        "maximum_bit_depth": 24,
                        "maximum_sampling_rate": 88.2,
                        "performer": {"name": "Daft Punk"},
                        "album": {
                            "title": "Random Access Memories",
                            "image": {"large": "https://static.qobuz.com/cover.jpg"},
                        },
                    }
                ]
            }
        }
    )

    # Simular que calidad 7 no devuelve URL y hace fallback limpio a calidad 6 (CD FLAC)
    async def fake_get_url(track_id: str, quality: int):
        if quality == 7:
            return None
        if quality == 6:
            return {
                "url": f"https://streaming.qobuz.com/{track_id}.flac",
                "format_id": 6,
                "bit_depth": 16,
                "sampling_rate": 44.1,
            }
        return None

    fake_client.get_track_url = AsyncMock(side_effect=fake_get_url)

    catalog = QobuzCatalogService(api_client_getter=lambda: fake_client, max_quality=7)
    assert catalog.is_authenticated is True
    assert catalog._extract_track_id("https://open.qobuz.com/track/77889900") == "77889900"

    track = await catalog.search_track("Instant Crush")
    assert track is not None
    assert track.track_id == "77889900"
    assert track.artist == "Daft Punk"
    assert track.hires is True
    assert track.duration_ms == 337_000

    resolved = await catalog.resolve_stream_url("77889900")
    assert resolved is not None
    url, label = resolved
    assert url == "https://streaming.qobuz.com/77889900.flac"
    assert "16-bit" in label


# ============================================================================
# 4. DiscordVoiceBackend (Puente Qobuz Connect)
# ============================================================================


async def test_discord_voice_backend_lifecycle_seek_and_interrupt() -> None:
    register_discord_backend()
    fake_mgr = MagicMock()
    fake_mgr.play_qobuz_connect_stream = AsyncMock(return_value=True)
    fake_mgr.pause_qobuz_connect = AsyncMock()
    fake_mgr.resume_qobuz_connect = AsyncMock(return_value=True)
    fake_mgr.stop_qobuz_connect = AsyncMock()

    DiscordVoiceBackend.bind_audio_manager(fake_mgr)

    qp_cfg = build_qobuz_proxy_app(make_test_settings())._config
    qp_cfg.backend.type = "discord"
    backend = await BackendFactory.create_from_config(qp_cfg)
    assert isinstance(backend, DiscordVoiceBackend)

    assert await backend.connect() is True
    assert backend.is_connected() is True

    meta = BackendTrackMetadata(
        track_id="1001",
        title="Touch",
        artist="Daft Punk",
        duration_ms=498_000,
    )

    interrupted_positions: list[int] = []
    backend.on_playback_interrupted(lambda pos: interrupted_positions.append(pos))

    await backend.play("https://cdn.qobuz.com/1001.flac", meta)
    assert await backend.get_state() == PlaybackState.PLAYING

    # Seek en vivo reinicia FFmpeg en la nueva posición sin enviar nuevo embed
    await backend.seek(90_000)
    pos = await backend.get_position()
    assert 90_000 <= pos <= 92_000
    last_call = fake_mgr.play_qobuz_connect_stream.await_args_list[-1].kwargs
    assert last_call["position_ms"] == 90_000
    assert last_call["send_embed"] is False

    # Pause -> Seek diferido -> Resume re-abre FFmpeg en la posición buscada
    await backend.pause()
    assert await backend.get_state() == PlaybackState.PAUSED
    await backend.seek(150_000)
    assert await backend.get_position() == 150_000
    assert await backend.resume() is True
    resume_call = fake_mgr.play_qobuz_connect_stream.await_args_list[-1].kwargs
    assert resume_call["position_ms"] == 150_000

    # Volumen
    await backend.set_volume(65)
    assert await backend.get_volume() == 65
    fake_mgr.set_qobuz_connect_volume.assert_called_with(65)

    # Interrupción externa desde Discord (ej. dueño sale del canal)
    await backend.interrupt_from_discord()
    assert await backend.get_state() == PlaybackState.STOPPED
    assert len(interrupted_positions) == 1
    assert interrupted_positions[0] >= 150_000


async def test_discord_backend_interrupts_when_owner_absent() -> None:
    fake_mgr = MagicMock()
    fake_mgr.play_qobuz_connect_stream = AsyncMock(return_value=False)

    backend = DiscordVoiceBackend(audio_manager=fake_mgr)
    interrupted: list[int] = []
    backend.on_playback_interrupted(lambda pos: interrupted.append(pos))

    meta = BackendTrackMetadata(track_id="2002", title="Veridis Quo", duration_ms=345_000)
    await backend.play("https://cdn.qobuz.com/2002.flac", meta)
    assert await backend.get_state() == PlaybackState.STOPPED

    await asyncio.sleep(0.08)
    assert interrupted == [0]


# ============================================================================
# 5. Reglas de Presencia y Convivencia en AudioManager
# ============================================================================


def _make_audio_manager_fixture(allow_others: bool = True):
    settings = make_test_settings(
        owner_discord_id=111,
        qobuz_allow_others_when_owner_present=allow_others,
    )
    fake_bot = MagicMock()
    fake_bot.is_ready.return_value = False
    fake_bot.user = SimpleNamespace(id=999)
    fake_bot.guilds = []
    fake_bot.voice_clients = []
    fake_bot.get_guild.return_value = None

    fake_qobuz = MagicMock(spec=QobuzCatalogService)
    fake_qobuz.is_authenticated = True
    fake_yt = MagicMock(spec=YouTubeSourceService)

    mgr = AudioManager(
        bot=fake_bot,
        settings=settings,
        qobuz_catalog=fake_qobuz,
        youtube_service=fake_yt,
    )
    return mgr, fake_bot, fake_qobuz, fake_yt


def test_playqobuz_permission_rules() -> None:
    mgr, _, fake_qobuz, _ = _make_audio_manager_fixture(allow_others=True)

    friend = SimpleNamespace(id=222)
    owner = SimpleNamespace(id=111)

    # Canal sin el dueño -> bloqueado y sugiere /play
    ch_without_owner = SimpleNamespace(voice_states={222: object()}, members=[friend])
    ok, msg = mgr.check_playqobuz_permission(friend, ch_without_owner)  # type: ignore[arg-type]
    assert ok is False
    assert "/play" in msg

    # Canal CON el dueño en voice_states (incluso sin members cacheados) -> permitido
    ch_with_owner = SimpleNamespace(voice_states={111: object(), 222: object()}, members=[])
    ok2, _ = mgr.check_playqobuz_permission(friend, ch_with_owner)  # type: ignore[arg-type]
    assert ok2 is True

    # Si QOBUZ_ALLOW_OTHERS_WHEN_OWNER_PRESENT=false -> solo dueño puede ejecutar /playqobuz
    mgr_strict, _, _, _ = _make_audio_manager_fixture(allow_others=False)
    ok_friend, _ = mgr_strict.check_playqobuz_permission(friend, ch_with_owner)  # type: ignore[arg-type]
    ok_owner, _ = mgr_strict.check_playqobuz_permission(owner, ch_with_owner)  # type: ignore[arg-type]
    assert ok_friend is False
    assert ok_owner is True

    # Si Qobuz no está autenticado -> avisa enlace localhost
    fake_qobuz.is_authenticated = False
    ok_unauth, msg_unauth = mgr.check_playqobuz_permission(owner, ch_with_owner)  # type: ignore[arg-type]
    assert ok_unauth is False
    assert "localhost" in msg_unauth


async def test_owner_leaving_stops_qobuz_connect_but_keeps_youtube_playing() -> None:
    mgr, fake_bot, _, _ = _make_audio_manager_fixture()

    friend = SimpleNamespace(id=222, bot=False)
    owner = SimpleNamespace(id=111, bot=False)

    fake_vc = MagicMock()
    fake_vc.is_connected.return_value = True
    fake_vc.is_playing.return_value = True
    fake_vc.is_paused.return_value = False

    bot_channel = SimpleNamespace(
        voice_states={222: object()},
        members=[friend],
        guild=None,
    )
    fake_vc.channel = bot_channel

    fake_guild = SimpleNamespace(id=555666777, voice_client=fake_vc, get_member=lambda uid: friend)
    bot_channel.guild = fake_guild
    owner.guild = fake_guild
    fake_bot.get_guild.return_value = fake_guild

    # Escenario A: Está sonando YouTube + hay 1 Qobuz y 1 YouTube en cola -> el dueño sale
    yt_playing = QueueItem.from_youtube(
        YouTubeTrackResult(
            video_id="v1",
            title="YT Playing",
            artist="Artist",
            duration_ms=180_000,
            artwork_url="",
            webpage_url="https://youtu.be/v1",
            stream_url="https://audio/v1",
            quality_label="OPUS",
            fetched_at=100.0,
        ),
        "Amigo",
        222,
    )
    qb_queued = QueueItem.from_qobuz(
        QobuzTrackResult(
            track_id="99",
            title="Qobuz Secret",
            artist="Artist",
            album="Album",
            duration_ms=200_000,
            artwork_url="",
            external_url="https://open.qobuz.com/track/99",
        ),
        "OwnerUser",
        111,
    )
    yt_queued = QueueItem.from_youtube(
        YouTubeTrackResult(
            video_id="v2",
            title="YT Next",
            artist="Artist",
            duration_ms=180_000,
            artwork_url="",
            webpage_url="https://youtu.be/v2",
            stream_url="https://audio/v2",
            quality_label="OPUS",
            fetched_at=100.0,
        ),
        "Amigo",
        222,
    )

    mgr._mode = PlaybackMode.QUEUE
    mgr._current_item = yt_playing
    mgr._queue.extend([qb_queued, yt_queued])

    await mgr.handle_voice_state_update(
        owner,  # type: ignore[arg-type]
        SimpleNamespace(channel=bot_channel),  # type: ignore[arg-type]
        SimpleNamespace(channel=None),  # type: ignore[arg-type]
    )

    # YouTube NO se interrumpió, pero la pista de Qobuz en cola sí fue retirada
    fake_vc.stop.assert_not_called()
    assert mgr._current_item == yt_playing
    assert len(mgr._queue) == 1
    assert mgr._queue[0].title == "YT Next"

    # Escenario B: Estaba sonando Qobuz Connect y el dueño sale -> detiene voz e interrumpe Qobuz
    fake_backend = MagicMock()
    fake_backend.interrupt_from_discord = AsyncMock()
    mgr.register_connect_backend(fake_backend)
    mgr._queue.clear()
    mgr._mode = PlaybackMode.QOBUZ_CONNECT

    await mgr.handle_voice_state_update(
        owner,  # type: ignore[arg-type]
        SimpleNamespace(channel=bot_channel),  # type: ignore[arg-type]
        SimpleNamespace(channel=None),  # type: ignore[arg-type]
    )

    fake_vc.stop.assert_called_once()
    fake_backend.interrupt_from_discord.assert_awaited_once()
    assert mgr.mode == PlaybackMode.IDLE


# ============================================================================
# 6. Smoke Test de QobuzProxy WebUI OAuth + Registro de Comandos Slash
# ============================================================================


async def test_qobuz_webui_starts_and_serves_status() -> None:
    port = get_free_port()
    settings = make_test_settings(webui_bind_address="127.0.0.1", webui_port=port)
    qobuz_app = build_qobuz_proxy_app(settings)

    await qobuz_app.start()
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(f"http://127.0.0.1:{port}/api/status") as resp:
                assert resp.status == 200
                payload = await resp.json()
                assert "auth" in payload and payload["auth"]["authenticated"] is False
                assert len(payload["speakers"]) == 1
                assert payload["speakers"][0]["backend"] == "discord"
                assert payload["speakers"][0]["name"] == "TestBotQobuz"

            async with session.get(f"http://127.0.0.1:{port}/") as html_resp:
                assert html_resp.status == 200
                html_text = await html_resp.text()
                assert "Qobuz" in html_text
    finally:
        await qobuz_app.stop()


async def test_hybrid_bot_registers_all_slash_commands() -> None:
    settings = make_test_settings(webui_port=get_free_port(), qobuz_cloud_connect=False)
    bot = HybridQobuzDiscordBot(settings)
    from bot.cogs.music import MusicCog

    await bot.add_cog(MusicCog(bot, bot.audio_manager, bot.qobuz_app))
    cmd_names = {cmd.name for cmd in bot.tree.get_commands()}
    expected = {
        "play",
        "playqobuz",
        "join",
        "leave",
        "pause",
        "resume",
        "skip",
        "stop",
        "nowplaying",
        "queue",
        "qobuzstatus",
    }
    assert expected.issubset(cmd_names)
    await bot.close()


# ============================================================================
# 7. Auto-Registro Qobuz Cloud y Soporte de Cookies YouTube (VPS/Docker)
# ============================================================================


async def test_qobuz_cloud_auto_registrar_passive_setup(monkeypatch) -> None:
    from bot.qobuz_cloud_connect import QobuzCloudAutoRegistrar
    from qobuz_proxy.auth.tokens import WSToken

    port = get_free_port()
    settings = make_test_settings(webui_bind_address="127.0.0.1", webui_port=port)
    qobuz_app = build_qobuz_proxy_app(settings)
    registrar = QobuzCloudAutoRegistrar(qobuz_app)

    fake_api = MagicMock()
    fake_api.user_id = "12345"
    fake_api.user_auth_token = "tok-abc"
    fake_api.app_id = "app-1"
    fake_api.app_secret = "sec-1"
    fake_api.get_ws_token = AsyncMock(
        return_value=WSToken(jwt="jwt-speaker", exp_s=9_999_999_999, endpoint="wss://example.invalid/ws")
    )

    fake_speaker = MagicMock()
    fake_speaker.name = "TestBotQobuz"
    fake_speaker._is_running = True
    fake_speaker._config = SimpleNamespace(
        uuid="11111111-2222-3333-4444-555555555555",
        name="TestBotQobuz",
        device_type="speaker",
    )
    fake_speaker._ws_manager = None

    observed_activate_flags: list[bool] = []

    async def fake_setup_ws(tokens):
        from qobuz_proxy.connect.ws_manager import WsManager

        dummy_ws = MagicMock()
        dummy_ws.is_connected = True
        dummy_ws._should_run = True
        # Verificar que WsManager.set_tokens está parcheado en modo pasivo (activate=False)
        probe_obj = MagicMock()
        with monkeypatch.context() as m:
            called_with = {}

            def spy_orig(self_ws, tok, *, activate=False):
                called_with["activate"] = activate

            # Llamamos al wrapper activo actualmente en WsManager.set_tokens
            WsManager.set_tokens(probe_obj, tokens, activate=True)
        fake_speaker._ws_manager = dummy_ws

    fake_speaker._setup_websocket = AsyncMock(side_effect=fake_setup_ws)

    monkeypatch.setattr(
        "bot.qobuz_cloud_connect.discover_cloud_session_id",
        AsyncMock(return_value="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"),
    )

    from qobuz_proxy.connect.ws_manager import WsManager

    orig_set = WsManager.set_tokens

    def spy_set_tokens(self_ws, tok, *, activate=False):
        observed_activate_flags.append(activate)

    monkeypatch.setattr(WsManager, "set_tokens", spy_set_tokens)

    qobuz_app._api_client = fake_api
    qobuz_app._speakers = [fake_speaker]

    ok = await registrar.ensure_registered()
    assert ok is True
    assert registrar.session_id == "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    # Garantiza que al arrancar NO roba el audio activo (activate=False)
    assert observed_activate_flags == [False]

    # Una segunda llamada cuando ya está conectado NO vuelve a pedir tokens ni reconectar
    fake_speaker._setup_websocket.reset_mock()
    ok_again = await registrar.ensure_registered()
    assert ok_again is True
    fake_speaker._setup_websocket.assert_not_awaited()

    monkeypatch.setattr(WsManager, "set_tokens", orig_set)


def test_youtube_cookies_file_passed_to_ytdlp(tmp_path, monkeypatch) -> None:
    cookies = tmp_path / "youtube_cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    captured_opts: dict = {}

    class DummyYDL:
        def __init__(self, opts):
            captured_opts.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, target, download=False):
            return {
                "id": "abc123",
                "title": "Song",
                "uploader": "Channel",
                "duration": 120,
                "url": "https://googlevideo.example/audio",
                "webpage_url": "https://www.youtube.com/watch?v=abc123",
            }

    monkeypatch.setattr("bot.youtube_source.yt_dlp.YoutubeDL", DummyYDL)
    res = YouTubeSourceService._extract_sync("ytsearch1:test", cookies_file=cookies)
    assert res is not None
    assert captured_opts.get("cookiefile") == str(cookies)


async def test_mdns_container_safe_handles_blocked_multicast() -> None:
    from bot.main import _make_mdns_container_safe
    from qobuz_proxy.connect.discovery import DiscoveryService

    _make_mdns_container_safe()
    fake_discovery = SimpleNamespace(
        _zeroconf=MagicMock(),
        _service_info=MagicMock(),
        _get_local_ip=lambda: (_ for _ in ()).throw(OSError("UDP 5353 blocked in container")),
    )
    # No debe propagar OSError cuando multicast está bloqueado en paneles como bot-hosting.net
    await DiscoveryService._register_mdns(fake_discovery)  # type: ignore[arg-type]
    assert fake_discovery._zeroconf is None


def test_youtube_bot_check_raises_auth_required_error(monkeypatch) -> None:
    from bot.youtube_source import YouTubeAuthRequiredError

    class BotBlockedYDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, target, download=False):
            raise RuntimeError(
                "ERROR: [youtube] IT5RmPy0Tf4: Sign in to confirm you’re not a bot."
            )

    monkeypatch.setattr("bot.youtube_source.yt_dlp.YoutubeDL", BotBlockedYDL)
    with pytest.raises(YouTubeAuthRequiredError):
        YouTubeSourceService._extract_sync("ytsearch1:gamina")


def test_quickjs_ejs_provider_registered() -> None:
    from bot.youtube_source import register_quickjs_ejs_provider

    assert register_quickjs_ejs_provider() is True
