"""
Configuración centralizada de BotQobuz.

Carga variables desde `.env`, prepara `QOBUZPROXY_DATA_DIR` antes de importar
`qobuz_proxy` y localiza automáticamente `ffmpeg.exe` en Windows (PATH o WinGet).
"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# CRÍTICO: qobuz_proxy.auth.credentials evalúa QOBUZPROXY_DATA_DIR al importarse.
# Fijarlo aquí garantiza que el token OAuth quede guardado en ./data/credentials.json.
os.environ.setdefault("QOBUZPROXY_DATA_DIR", str(DATA_DIR))

load_dotenv(PROJECT_ROOT / ".env")

VALID_QOBUZ_QUALITIES = {5, 6, 7, 27}
VALID_DEVICE_TYPES = {
    "speaker",
    "streamer",
    "tv",
    "soundbar",
    "computer",
    "mobile",
    "cast",
    "headphones",
    "tablet",
}


class SettingsError(ValueError):
    """Error de validación en la configuración del bot."""


def resolve_ffmpeg_path(explicit_path: str = "") -> str:
    """
    Localiza el ejecutable `ffmpeg` en el sistema.

    Busca en:
    1. Ruta explícita en `FFMPEG_PATH`
    2. `PATH` actual del proceso (`shutil.which`)
    3. Enlaces y paquetes instalados por `winget` en Windows (`%LOCALAPPDATA%\\Microsoft\\WinGet`)
    """
    if explicit_path:
        candidate = Path(explicit_path).expanduser()
        if candidate.is_file():
            _ensure_dir_on_path(candidate.parent)
            return str(candidate)
        found_explicit = shutil.which(explicit_path)
        if found_explicit:
            return found_explicit

    found = shutil.which("ffmpeg")
    if found:
        return found

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        base = Path(local_app_data) / "Microsoft" / "WinGet"
        winget_link = base / "Links" / "ffmpeg.exe"
        if winget_link.is_file():
            _ensure_dir_on_path(winget_link.parent)
            return str(winget_link)

        packages_dir = base / "Packages"
        if packages_dir.is_dir():
            for pkg in packages_dir.glob("Gyan.FFmpeg*"):
                for exe in pkg.rglob("ffmpeg.exe"):
                    _ensure_dir_on_path(exe.parent)
                    return str(exe)

    # Fallback estándar si se agregará después al PATH
    return "ffmpeg"


def _ensure_dir_on_path(directory: Path) -> None:
    """Agrega un directorio al PATH del proceso actual si aún no figura."""
    dir_str = str(directory)
    current_path = os.environ.get("PATH", "")
    parts = current_path.split(os.pathsep) if current_path else []
    if dir_str not in parts:
        os.environ["PATH"] = f"{dir_str}{os.pathsep}{current_path}" if current_path else dir_str


def ensure_js_runtime_on_path() -> None:
    """Asegura que el binario `deno` (instalado vía pip/.local/bin) esté en PATH para yt-dlp EJS."""
    candidates = [
        Path(sys.executable).resolve().parent,
        Path.home() / ".local" / "bin",
    ]
    try:
        import deno  # type: ignore[import-not-found]

        find_bin = getattr(deno, "find_deno_bin", None)
        if callable(find_bin):
            deno_exe = Path(find_bin()).resolve()
            if deno_exe.is_file():
                candidates.insert(0, deno_exe.parent)
    except Exception:
        pass

    for folder in candidates:
        if folder.is_dir():
            _ensure_dir_on_path(folder)


ensure_js_runtime_on_path()


def _parse_bool(raw: str, default: bool = True) -> bool:
    val = raw.strip().lower()
    if not val:
        return default
    return val in {"1", "true", "yes", "on", "si", "sí"}


def _parse_optional_int(raw: str) -> Optional[int]:
    cleaned = raw.strip()
    if not cleaned or cleaned == "123456789012345678":
        return None
    try:
        return int(cleaned)
    except ValueError as exc:
        raise SettingsError(f"Valor numérico inválido: {raw!r}") from exc


@dataclass(frozen=True)
class BotSettings:
    """Configuración inmutable de ejecución para BotQobuz."""

    discord_bot_token: str
    owner_discord_id: int
    discord_guild_id: Optional[int]
    qobuz_connect_name: str
    qobuz_device_type: str
    qobuz_max_quality: int
    qobuz_allow_others_when_owner_present: bool
    webui_bind_address: str
    webui_port: int
    log_level: str
    ffmpeg_path: str
    qobuz_cloud_connect: bool = True
    youtube_cookies_file: Optional[Path] = None
    data_dir: Path = DATA_DIR

    @classmethod
    def from_env(cls) -> "BotSettings":
        """Construye `BotSettings` leyendo variables de entorno."""
        token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()

        owner_raw = os.environ.get("OWNER_DISCORD_ID", "0").strip()
        try:
            owner_id = int(owner_raw) if owner_raw else 0
        except ValueError as exc:
            raise SettingsError(
                f"OWNER_DISCORD_ID debe ser tu ID numérico de Discord (recibido: {owner_raw!r})"
            ) from exc

        guild_id = _parse_optional_int(os.environ.get("DISCORD_GUILD_ID", ""))

        connect_name = os.environ.get("QOBUZ_CONNECT_NAME", "BotQobuz Discord").strip() or (
            "BotQobuz Discord"
        )
        device_type = os.environ.get("QOBUZ_DEVICE_TYPE", "speaker").strip().lower() or "speaker"
        if device_type not in VALID_DEVICE_TYPES:
            raise SettingsError(
                f"QOBUZ_DEVICE_TYPE inválido ({device_type!r}). "
                f"Valores permitidos: {', '.join(sorted(VALID_DEVICE_TYPES))}"
            )

        quality_raw = os.environ.get("QOBUZ_MAX_QUALITY", "6").strip()
        try:
            max_quality = int(quality_raw)
        except ValueError as exc:
            raise SettingsError(
                f"QOBUZ_MAX_QUALITY inválido ({quality_raw!r}). Usa 5, 6, 7 o 27."
            ) from exc
        if max_quality not in VALID_QOBUZ_QUALITIES:
            raise SettingsError(
                f"QOBUZ_MAX_QUALITY={max_quality} no es válido. Usa 5 (MP3), 6 (CD), 7 (96kHz) o 27 (192kHz)."
            )

        allow_others = _parse_bool(
            os.environ.get("QOBUZ_ALLOW_OTHERS_WHEN_OWNER_PRESENT", "true"),
            default=True,
        )

        bind_address = os.environ.get("WEBUI_BIND_ADDRESS", "0.0.0.0").strip() or "0.0.0.0"
        # En paneles Pterodactyl (bot-hosting.net) si no se define WEBUI_PORT usa SERVER_PORT o 8689
        port_raw = (
            os.environ.get("WEBUI_PORT", "").strip()
            or os.environ.get("SERVER_PORT", "").strip()
            or "8689"
        )
        try:
            webui_port = int(port_raw)
        except ValueError as exc:
            raise SettingsError(f"WEBUI_PORT inválido: {port_raw!r}") from exc
        if not (1 <= webui_port <= 65535):
            raise SettingsError(f"WEBUI_PORT fuera de rango (1-65535): {webui_port}")

        log_level = os.environ.get("LOG_LEVEL", "info").strip().lower() or "info"
        ffmpeg_path = resolve_ffmpeg_path(os.environ.get("FFMPEG_PATH", "").strip())
        cloud_connect = _parse_bool(os.environ.get("QOBUZ_CLOUD_CONNECT", "true"), default=True)

        cookies_raw = os.environ.get("YOUTUBE_COOKIES_FILE", "").strip()
        cookies_path: Optional[Path] = None
        if cookies_raw:
            candidate = Path(cookies_raw).expanduser()
            if candidate.is_file():
                cookies_path = candidate
        else:
            default_cookies = DATA_DIR / "youtube_cookies.txt"
            if default_cookies.is_file():
                cookies_path = default_cookies

        return cls(
            discord_bot_token=token,
            owner_discord_id=owner_id,
            discord_guild_id=guild_id,
            qobuz_connect_name=connect_name,
            qobuz_device_type=device_type,
            qobuz_max_quality=max_quality,
            qobuz_allow_others_when_owner_present=allow_others,
            webui_bind_address=bind_address,
            webui_port=webui_port,
            log_level=log_level,
            ffmpeg_path=ffmpeg_path,
            qobuz_cloud_connect=cloud_connect,
            youtube_cookies_file=cookies_path,
            data_dir=DATA_DIR,
        )

    def validate_for_discord(self) -> None:
        """Verifica que las credenciales mínimas de Discord estén configuradas."""
        missing: list[str] = []
        if not self.discord_bot_token or self.discord_bot_token == "tu_token_de_discord_aqui":
            missing.append("DISCORD_BOT_TOKEN (token real del bot desde Discord Developer Portal)")
        if self.owner_discord_id <= 0 or self.owner_discord_id == 123456789012345678:
            missing.append("OWNER_DISCORD_ID (tu ID numérico de usuario en Discord)")

        if missing:
            items = "\n  - ".join(missing)
            raise SettingsError(
                f"Faltan variables obligatorias en tu archivo .env:\n  - {items}\n"
                f"Copia .env.example a .env y completa tus datos."
            )
