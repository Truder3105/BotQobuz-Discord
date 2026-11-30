"""
Auto-registro directo en la nube de **Qobuz Connect** (`HTTPS/WSS TCP 443`).

Por defecto, `qobuz-proxy` espera pasivamente un paquete mDNS (`UDP 5353`) en la red local,
lo cual impide:
1. Que la app de escritorio de Qobuz en el mismo PC con Windows vea el dispositivo (por falta
   de *multicast loopback* en Windows).
2. Que el bot funcione 24/7 alojado en un contenedor Docker o VPS en la nube fuera de casa.

Este módulo resuelve ambos casos: usa las credenciales OAuth guardadas para descubrir el
`session_uuid` activo en la nube (`CtrlSrvrJoinSession` -> `SrvrCtrlSessionState`) y conecta
el `Speaker` al WebSocket de Qobuz Cloud en modo pasivo (`activate=False`), haciéndolo
visible al instante en **Windows Desktop, Android, iOS y Web** sin cortar lo que ya escuchas.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from typing import Optional

import websockets
from qobuz_proxy.app import QobuzProxy
from qobuz_proxy.auth.api_client import QobuzAPIClient
from qobuz_proxy.auth.oauth import OAUTH_APP_ID, OAUTH_APP_SECRET
from qobuz_proxy.config import DEVICE_TYPES
from qobuz_proxy.connect.protocol import MessageType, ProtocolCodec, QConnectProto
from qobuz_proxy.connect.types import ConnectTokens, JWTConnectToken
from qobuz_proxy.connect.ws_manager import WsManager
from qobuz_proxy.proto import common as common_pb2
from qobuz_proxy.proto import envelope as envelope_pb2
from qobuz_proxy.proto import payload as payload_pb2

logger = logging.getLogger(__name__)

MSG_CTRL_JOIN_SESSION = 61
MSG_SRVR_SESSION_STATE = 81
BACKEND_CHANNEL = b"\x02"
WATCHDOG_INTERVAL_SECONDS = 45.0


def _uuid_bytes(uuid_str: str) -> bytes:
    try:
        return uuid.UUID(uuid_str).bytes
    except ValueError:
        return uuid.uuid4().bytes


def _iter_decoded_frames(codec: ProtocolCodec, raw: bytes):
    """Itera sobre uno o varios frames concatenados dentro de un mensaje WebSocket."""
    offset = 0
    total = len(raw)
    while offset < total:
        try:
            msg_type = MessageType(raw[offset])
        except ValueError:
            break
        length, next_off = codec._decode_varint(raw, offset + 1)
        if next_off < 0 or next_off + length > total:
            break
        frame_body = raw[next_off : next_off + length]
        offset = next_off + length
        yield codec._decode_by_type(msg_type, frame_body)


async def discover_cloud_session_id(
    *,
    user_id: str,
    user_auth_token: str,
    device_uuid: str,
    device_name: str,
    device_type: str = "speaker",
    app_id: str = OAUTH_APP_ID,
    app_secret: str = OAUTH_APP_SECRET,
    timeout_s: float = 8.0,
) -> Optional[str]:
    """
    Obtiene el `session_id` activo de la cuenta en Qobuz Cloud vía `CtrlSrvrJoinSession`.
    """
    probe_client = QobuzAPIClient(app_id, app_secret)
    probe_client.user_id = user_id
    probe_client.user_auth_token = user_auth_token

    ws_tok = await probe_client.get_ws_token()
    if not ws_tok or not ws_tok.is_valid():
        logger.warning("No se pudo emitir token WS para descubrir la sesión de Qobuz Cloud")
        return None

    dev_uuid_bytes = _uuid_bytes(device_uuid)
    codec = ProtocolCodec(dev_uuid_bytes)

    try:
        async with websockets.connect(
            ws_tok.endpoint,
            origin="https://play.qobuz.com",
            subprotocols=["qws"],
            ping_interval=10.0,
            ping_timeout=20.0,
            open_timeout=timeout_s,
        ) as ws:
            # 1. Autenticar socket
            await ws.send(codec.encode_authenticate(ws_tok.jwt))

            # 2. Suscribirse al canal global de QConnect de la cuenta
            sub = envelope_pb2.Subscribe()
            sub.msgId = codec._next_msg_id()
            sub.msgDate = int(time.time() * 1000)
            sub.proto = QConnectProto.QP_QCONNECT
            await ws.send(codec._pack_frame(MessageType.SUBSCRIBE, sub.SerializeToString()))

            # 3. Solicitar estado de sesión enviando CtrlSrvrJoinSession al canal backend (0x02)
            dev = common_pb2.DeviceInfo()
            dev.deviceUuid = dev_uuid_bytes
            dev.friendlyName = device_name
            dev.brand = "BotQobuz"
            dev.model = "Discord"
            dev.type = DEVICE_TYPES.get(device_type, 1)
            dev.softwareVersion = "py-1.0.0"

            caps = common_pb2.DeviceCapabilities()
            caps.minAudioQuality = 1
            caps.maxAudioQuality = 4
            caps.volumeRemoteControl = 2
            dev.capabilities.CopyFrom(caps)

            ctrl_join = payload_pb2.CtrlSrvrJoinSession()
            ctrl_join.deviceInfo.CopyFrom(dev)

            qc_msg = payload_pb2.QConnectMessage()
            qc_msg.messageType = MSG_CTRL_JOIN_SESSION
            qc_msg.ctrlSrvrJoinSession.CopyFrom(ctrl_join)

            batch = payload_pb2.QConnectBatch()
            batch.messagesTime = int(time.time() * 1000)
            batch.messagesId = 1
            batch.messages.append(qc_msg)

            env_payload = envelope_pb2.Payload()
            env_payload.msgId = codec._next_msg_id()
            env_payload.msgDate = int(time.time() * 1000)
            env_payload.proto = QConnectProto.QP_QCONNECT
            env_payload.dests.append(BACKEND_CHANNEL)
            env_payload.payload = batch.SerializeToString()

            await ws.send(codec._pack_frame(MessageType.PAYLOAD, env_payload.SerializeToString()))

            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                remaining = max(0.5, deadline - time.monotonic())
                raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
                if not isinstance(raw, bytes):
                    continue
                for dec in _iter_decoded_frames(codec, raw):
                    if dec.msg_type == MessageType.PAYLOAD and dec.payload:
                        in_batch = codec.decode_qconnect_batch(dec.payload)
                        if not in_batch:
                            continue
                        for m in in_batch.messages:
                            if (
                                m.messageType == MSG_SRVR_SESSION_STATE
                                and m.HasField("srvrCtrlSessionState")
                            ):
                                sess_bytes = bytes(m.srvrCtrlSessionState.sessionUuid)
                                if len(sess_bytes) == 16:
                                    return str(uuid.UUID(bytes=sess_bytes))
    except Exception as exc:
        logger.warning("Error descubriendo sesión en la nube de Qobuz Connect: %s", exc)

    return None


class QobuzCloudAutoRegistrar:
    """
    Mantiene el altavoz del bot registrado permanentemente en la sesión Cloud de Qobuz.
    """

    def __init__(self, qobuz_app: QobuzProxy) -> None:
        self._app = qobuz_app
        self._lock = asyncio.Lock()
        self._watchdog_task: Optional[asyncio.Task[None]] = None
        self._running = False
        self._last_session_id: str = ""
        self._install_auth_hook()

    @property
    def is_cloud_connected(self) -> bool:
        if not self._app._speakers:
            return False
        ws_mgr = self._app._speakers[0]._ws_manager
        return bool(ws_mgr is not None and ws_mgr.is_connected)

    @property
    def session_id(self) -> str:
        return self._last_session_id

    def _install_auth_hook(self) -> None:
        """Dispara auto-registro inmediato cuando el usuario inicia sesión en la Web UI :8689."""
        orig_on_auth = self._app._on_auth_token

        async def _hooked_on_auth(
            user_id: str,
            auth_token: str,
            profile: dict[str, str] | None = None,
            **kwargs: object,
        ) -> bool:
            ok = await orig_on_auth(user_id, auth_token, profile=profile, **kwargs)
            if ok and self._running:
                asyncio.create_task(self.ensure_registered())
            return ok

        self._app._on_auth_token = _hooked_on_auth  # type: ignore[method-assign]
        if self._app._web_app is not None:
            self._app._web_app["on_auth_token"] = _hooked_on_auth

    async def start(self) -> None:
        """Arranca el registro inicial en la nube y el supervisor periódico."""
        if self._running:
            return
        self._running = True
        await self.ensure_registered()
        self._watchdog_task = asyncio.create_task(self._watchdog_loop())

    async def stop(self) -> None:
        """Detiene el supervisor en segundo plano."""
        self._running = False
        if self._watchdog_task and not self._watchdog_task.done():
            self._watchdog_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._watchdog_task
        self._watchdog_task = None

    async def ensure_registered(self) -> bool:
        """
        Si hay sesión OAuth activa y el altavoz aún no está conectado a Qobuz Cloud,
        descubre el `session_id` y establece la conexión WebSocket en modo pasivo.
        """
        async with self._lock:
            api_client = self._app._api_client
            if (
                api_client is None
                or not api_client.user_id
                or not api_client.user_auth_token
                or not self._app._speakers
            ):
                return False

            speaker = self._app._speakers[0]
            if not speaker._is_running:
                return False

            # Si el WebSocket del altavoz ya está activo o reconectando por su cuenta, no tocarlo
            if speaker._ws_manager is not None and speaker._ws_manager._should_run:
                return speaker._ws_manager.is_connected

            logger.info(
                "[%s] Registrando dispositivo directamente en Qobuz Cloud (sin depender de mDNS)...",
                speaker.name,
            )

            # 1. Descubrir session_id en la nube y cerrar el socket temporal
            session_id = await discover_cloud_session_id(
                user_id=api_client.user_id,
                user_auth_token=api_client.user_auth_token,
                device_uuid=speaker._config.uuid,
                device_name=speaker._config.name,
                device_type=speaker._config.device_type,
                app_id=api_client.app_id,
                app_secret=api_client.app_secret,
            )
            if not session_id:
                return False

            # 2. Emitir un nuevo token exclusivo para la conexión persistente del altavoz
            api_client._has_ws_token = False
            ws_tok = await api_client.get_ws_token()
            if not ws_tok or not ws_tok.is_valid():
                logger.warning("[%s] No se pudo emitir token WS para el altavoz", speaker.name)
                return False

            tokens = ConnectTokens(
                session_id=session_id,
                ws_token=JWTConnectToken(
                    jwt=ws_tok.jwt,
                    exp=ws_tok.exp_s,
                    endpoint=ws_tok.endpoint,
                ),
            )

            # 3. Iniciar WebSocket en modo PASIVO (activate=False) para aparecer en la lista
            #    de dispositivos de Windows, Android y Web sin robar el audio actual.
            await _setup_speaker_ws_passive(speaker, tokens)

            for _ in range(25):
                if speaker._ws_manager and speaker._ws_manager.is_connected:
                    break
                await asyncio.sleep(0.1)

            connected = bool(speaker._ws_manager and speaker._ws_manager.is_connected)
            if connected:
                self._last_session_id = session_id
                logger.info(
                    "[%s] Auto-registrado en Qobuz Cloud (sesión %s...) — "
                    "Ya aparece en Qobuz Desktop (Windows), Android y Web.",
                    speaker.name,
                    session_id[:8],
                )
            return connected

    async def _watchdog_loop(self) -> None:
        while self._running:
            try:
                await asyncio.sleep(WATCHDOG_INTERVAL_SECONDS)
                if not self._running:
                    break
                await self.ensure_registered()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.debug("Watchdog de Qobuz Cloud: %s", exc)


async def _setup_speaker_ws_passive(speaker: object, tokens: ConnectTokens) -> None:
    """
    Invoca `speaker._setup_websocket(tokens)` forzando `activate=False` únicamente
    durante esa llamada inicial para no interrumpir otra reproducción activa.
    """
    orig_set_tokens = WsManager.set_tokens

    def _passive_once(self_ws: WsManager, tok: ConnectTokens, *, activate: bool = False) -> None:
        orig_set_tokens(self_ws, tok, activate=False)

    WsManager.set_tokens = _passive_once  # type: ignore[method-assign]
    try:
        await speaker._setup_websocket(tokens)  # type: ignore[attr-defined]
    finally:
        WsManager.set_tokens = orig_set_tokens  # type: ignore[method-assign]
