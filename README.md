# BotQobuz Discord 🎶 (Qobuz Connect Cloud + `/playqobuz` + YouTube 24/7)

Bot híbrido para **Discord** en `Python 3.12` (`asyncio`) que unifica en un solo proceso:

1. **☁️ Receptor Qobuz Connect con Auto-Registro en la Nube ([`bot/qobuz_cloud_connect.py`](bot/qobuz_cloud_connect.py)):** Al iniciar, el bot registra automáticamente el altavoz en tu sesión de **Qobuz Cloud (`HTTPS/WSS puerto 443`)** en modo pasivo (sin cortar lo que ya estés escuchando). Aparece **al instante en Qobuz Desktop (Windows/macOS), Android, iOS y Reproductor Web**, incluso cuando corre en un servidor remoto con Docker.
2. **💠 Comando `/playqobuz` con autocompletado en vivo:** Busca y reproduce pistas directamente desde el catálogo de Qobuz en calidad **FLAC / Hi-Res** mientras el dueño (`OWNER_DISCORD_ID`) esté conectado en el canal de voz.
3. **🔴 Comando `/play` (YouTube vía `yt-dlp`):** Libre para **cualquier miembro del servidor**, esté presente el dueño o no.
4. **🔒 Protección automática de la cuenta de Qobuz:** Cuando el dueño sale del canal de voz, el bot detiene automáticamente cualquier reproducción activa de Qobuz (pausando la app) y retira las pistas pendientes de Qobuz en cola, dejando continuar las canciones de **YouTube** sin interrupción para los demás.
5. **🔐 Cifrado de voz DAVE (MLS E2EE):** Soporte completo del protocolo obligatorio de cifrado extremo a extremo de voz en Discord (`discord.py 2.7.x` + `davey 0.1.x` + `PyNaCl`).

---

## 🚀 Instalación y Ejecución Local (Windows / Linux / macOS)

### Requisitos previos
- **Python 3.12+**
- **FFmpeg** instalado en el `PATH` (en Windows se detecta automáticamente si se instaló con `winget install Gyan.FFmpeg`)

### 1. Crear aplicación en Discord Developer Portal
1. Ve a [Discord Developer Portal](https://discord.com/developers/applications) → **New Application** → sección **Bot** → genera tu **`DISCORD_BOT_TOKEN`**. *(No requiere activar ningún Privileged Gateway Intent).*
2. En **OAuth2 → URL Generator** selecciona:
   - **Scopes:** `bot` y `applications.commands`
   - **Bot Permissions:** `View Channels`, `Connect`, `Speak`, `Send Messages`, `Embed Links`
3. Invita el bot a tu servidor con la URL generada.

### 2. Configurar entorno e iniciar
```powershell
git clone https://github.com/Truder3105/BotQobuz-Discord.git
cd BotQobuz-Discord

python -m venv .venv
.\.venv\Scripts\pip install -e .

Copy-Item .env.example .env
# Edita .env con tu DISCORD_BOT_TOKEN, OWNER_DISCORD_ID y DISCORD_GUILD_ID
```

Ejecuta el bot (con [`iniciar_bot.bat`](iniciar_bot.bat) en Windows o por terminal):

```powershell
.\.venv\Scripts\python -m bot.main
```

### 3. Vincular cuenta de Qobuz (OAuth una sola vez)
1. Con el bot encendido, abre **`http://localhost:8689`** en tu navegador e inicia sesión en Qobuz.
2. El token queda guardado localmente en `data/credentials.json` (excluido por `.gitignore`) y el altavoz se auto-registra en **Qobuz Cloud** de inmediato.

---

## ☁️ Despliegue 24/7 con Docker (Servidor / VPS)

Incluye [`Dockerfile`](Dockerfile) y [`docker-compose.yml`](docker-compose.yml) multi-arquitectura (`x86_64` y `ARM64`, compatible con **Oracle Cloud Always Free**, Hetzner, DigitalOcean, etc.).

```bash
# Subir tu configuración y sesión OAuth ya iniciada (sin volver a loguearte):
scp .env usuario@IP_DEL_SERVIDOR:/opt/botqobuz/.env
scp data/credentials.json usuario@IP_DEL_SERVIDOR:/opt/botqobuz/data/credentials.json

# En el servidor:
cd /opt/botqobuz
docker compose up -d --build
docker compose logs -f
```

> **Seguridad del panel OAuth:** [`docker-compose.yml`](docker-compose.yml) publica el puerto únicamente en `127.0.0.1:8689`. Si necesitas autenticarte desde cero en un VPS remoto, abre un túnel SSH (`ssh -L 8689:127.0.0.1:8689 usuario@IP_DEL_SERVIDOR`) y visita `http://localhost:8689`.
>
> **Cookies opcionales de YouTube en VPS:** Si la IP del centro de datos recibe bloqueo anti-bot de YouTube al usar `/play`, coloca un archivo Netscape `data/youtube_cookies.txt` y el bot lo usará automáticamente.

---

## 🎛️ Comandos Slash Disponibles

| Comando | Descripción |
| :--- | :--- |
| `/play <búsqueda o URL>` | Busca y reproduce/encola desde **YouTube** (libre para todos los miembros). |
| `/playqobuz <búsqueda o URL>` | Busca (con autocompletado) y reproduce desde **Qobuz** cuando el dueño está en el canal. |
| `/nowplaying` | Muestra la tarjeta actual con carátula, origen (`🟦`/`💠`/`🔴`), calidad y barra de progreso. |
| `/queue` | Lista la canción en curso y las siguientes pistas indicando si son de YouTube o Qobuz. |
| `/pause` / `/resume` | Pausa o reanuda tanto la cola híbrida como una sesión activa de Qobuz Connect. |
| `/skip` | Salta a la siguiente canción de la cola o avanza pista en Qobuz Connect. |
| `/stop` | Detiene la música actual y limpia la cola. |
| `/join` / `/leave` | Conecta o desconecta manualmente al bot de tu canal de voz. |
| `/qobuzstatus` | Muestra el estado de **Qobuz Cloud (`☁️`)**, sesión OAuth y presencia del dueño. |

---

## 🧪 Diagnóstico y Tests

```powershell
.\.venv\Scripts\python -m bot.main --check
.\.venv\Scripts\python -m pytest -v
```

## 📄 Licencia

Distribuido bajo la licencia [MIT](LICENSE).
