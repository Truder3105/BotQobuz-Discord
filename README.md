<div align="center">

<img src="docs/assets/social-preview.png" alt="BotQobuz Discord Banner" width="100%" />

<br />

### 🌐 **🇪🇸 Español** · [🇬🇧 **Read in English (README.en.md)**](README.en.md)

[![Release](https://img.shields.io/github/v/release/Truder3105/BotQobuz-Discord?color=F5C542&label=Release)](https://github.com/Truder3105/BotQobuz-Discord/releases)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![discord.py 2.7 + DAVE E2EE](https://img.shields.io/badge/discord.py-2.7%20(DAVE%20E2EE)-5865F2?logo=discord&logoColor=white)](https://github.com/Rapptz/discord.py)
[![Qobuz Connect Hi-Res](https://img.shields.io/badge/Qobuz%20Connect-FLAC%2024--bit%2F192kHz-0070F3)](https://www.qobuz.com/)
[![Free Cloud 256MB Ready](https://img.shields.io/badge/Free%20Cloud-256MB%20RAM%20Ready-10B981)](https://bot-hosting.net/)
[![License: MIT](https://img.shields.io/badge/Licencia-MIT-yellow.svg)](LICENSE)
[![GitHub Stars](https://img.shields.io/github/stars/Truder3105/BotQobuz-Discord?style=social)](https://github.com/Truder3105/BotQobuz-Discord/stargazers)

**Convierte tu bot de Discord en un receptor oficial de Qobuz Connect en tiempo real (Hi-Res FLAC), con búsqueda directa `/playqobuz` y reproducción 24/7 desde YouTube (`/play`).**

</div>

---

## 📸 Vista Previa en Vivo

<table>
  <tr>
    <th width="55%">🟦 Salida nativa en Qobuz Desktop & Móvil</th>
    <th width="45%">🎛️ Tarjetas y controles en Discord</th>
  </tr>
  <tr>
    <td align="center">
      <img src="docs/assets/qobuz-connect-desktop.png" alt="Qobuz Connect seleccionando BotQobuz Discord en Hi-Res" width="100%" />
      <br />
      <sub>Aparece automáticamente en Windows, macOS, Android, iOS y Web vía Qobuz Cloud (puerto 443) sin depender de estar en la misma red Wi-Fi.</sub>
    </td>
    <td align="center">
      <img src="docs/assets/discord-live-embeds.png" alt="Tarjetas en vivo de Qobuz Connect y /playqobuz en Discord" width="100%" />
      <br />
      <sub>Soporta Qobuz Connect en vivo (<code>🟦</code>), búsqueda directa <code>/playqobuz</code> (<code>💠</code>), YouTube libre <code>/play</code> (<code>🔴</code>) y control bidireccional.</sub>
    </td>
  </tr>
</table>

---

## ✨ ¿Qué hace único a BotQobuz Discord?

- 🟦 **Qobuz Connect en Tiempo Real (Cloud WSS `443` + mDNS):** Aparece directamente en *"Elige tu salida de audio"* dentro de tu app oficial de **Qobuz en Windows, macOS, Android, iOS y Web**, incluso cuando el bot corre en un servidor en la nube remoto. Cambia de pista, adelanta en la barra de progreso (*seek*) y ajusta el volumen en vivo desde Qobuz.
- 💠 **Comando `/playqobuz` con Autocompletado en Vivo:** Busca canciones o pega enlaces de Qobuz directamente desde Discord en calidad **FLAC Lossless / Hi-Res (hasta 24-bit / 192 kHz)**.
- 🔴 **Comando `/play` (YouTube 24/7 para Todos):** Libre para cualquier miembro de tu servidor aunque tú no estés conectado. Incluye un motor JS en memoria con **`quickjs-ng` (~3 MB de RAM)** y caché persistente en disco para responder en ~2 segundos incluso en contenedores gratuitos de **256 MB de RAM**.
- 🔒 **Protección Automática de tu Cuenta Qobuz:** Qobuz Connect y `/playqobuz` solo funcionan mientras el dueño (`OWNER_DISCORD_ID`) está presente en el canal de voz. Si sales del canal, el bot pausa tu app de Qobuz y limpia las pistas de Qobuz en cola, pero **mantiene sonando YouTube sin interrumpir a tus amigos**.
- 🔐 **Audio Cifrado DAVE (MLS E2EE):** Totalmente compatible con el nuevo cifrado obligatorio de extremo a extremo en canales de voz de Discord (`discord.py 2.7` + `davey 0.1.x` + `PyNaCl`).

---

## 🏗️ Arquitectura de Funcionamiento

```mermaid
flowchart LR
    subgraph Fuentes["Fuentes de Audio"]
        QC["🟦 App Qobuz Oficial\n(PC / Android / iOS / Web)"]
        QS["💠 /playqobuz\n(Catálogo FLAC / Hi-Res)"]
        YT["🔴 /play\n(YouTube + QuickJS-NG)"]
    end

    subgraph Nucleo["BotQobuz Discord (Python 3.12 Asyncio)"]
        CR["☁️ QobuzCloudAutoRegistrar\n(WSS Puerto 443)"]
        AM["🎛️ AudioManager\n(Prioridad en vivo + Cola híbrida\n+ Guardián de presencia)"]
        FF["⚡ FFmpeg -> Opus 48 kHz"]
    end

    subgraph Discord["Servidor de Discord"]
        VC["🔊 Canal de Voz\n(Cifrado DAVE E2EE)"]
    end

    QC <-->|"Qobuz Connect"| CR
    CR --> AM
    QS --> AM
    YT --> AM
    AM --> FF --> VC
```

---

## 🎛️ Comandos Slash Disponibles

| Comando | Quién puede usarlo | Descripción |
| :--- | :--- | :--- |
| `/play <búsqueda o URL>` | Todos | Busca y reproduce o añade a la cola cualquier canción o enlace de **YouTube**. |
| `/playqobuz <búsqueda o URL>` | Dueño *(o miembros con el dueño en sala)* | Busca con **autocompletado en vivo** en el catálogo de **Qobuz** en calidad FLAC / Hi-Res. |
| `/nowplaying` | Todos | Muestra la tarjeta actual con carátula, origen (`🟦`/`💠`/`🔴`), calidad de audio y progreso. |
| `/queue` | Todos | Lista la pista actual y las próximas canciones en cola identificando si son de Qobuz o YouTube. |
| `/pause` / `/resume` | Todos | Pausa o reanuda tanto la cola híbrida como una transmisión en vivo de Qobuz Connect. |
| `/skip` | Todos | Salta a la siguiente canción de la cola o avanza pista directamente en tu app Qobuz. |
| `/stop` | Todos | Detiene la reproducción actual y vacía la cola. |
| `/join` / `/leave` | Todos | Conecta o desconecta manualmente al bot de tu canal de voz. |
| `/qobuzstatus` | Todos | Verifica el estado del enlace con **Qobuz Cloud (`☁️`)**, sesión OAuth y presencia del dueño. |

> 💡 **Tip de calidad en Discord:** Entra a *Editar canal* en tu canal de voz de Discord y sube la **Tasa de bits (Bitrate)** al máximo permitido por tu servidor (`96 kbps` gratis, o `128`–`384 kbps` con mejoras Nitro) para aprovechar al máximo la fuente FLAC de Qobuz.

---

## 🛠️ Paso Previo: Crear tu Bot en Discord (2 minutos)

1. Entra al [Discord Developer Portal](https://discord.com/developers/applications) y pulsa **New Application**.
2. En la sección **Bot**, pulsa **Reset Token** y guarda tu **`DISCORD_BOT_TOKEN`**. *(No necesitas activar ningún Privileged Gateway Intent).*
3. En **OAuth2 → URL Generator**:
   - **Scopes:** `bot` y `applications.commands`.
   - **Bot Permissions:** `View Channels`, `Connect`, `Speak`, `Send Messages` y `Embed Links`.
4. Abre el enlace generado e invita el bot a tu servidor.
5. En Discord, activa el *Modo Desarrollador* (*Ajustes → Avanzado*), haz clic derecho sobre tu perfil para copiar tu **`OWNER_DISCORD_ID`** y clic derecho sobre tu servidor para copiar tu **`DISCORD_GUILD_ID`**.

---

## 🚀 Opción 1: Ejecución Local en tu PC (Windows / Linux / macOS)

Ideal para probar el bot al instante y generar por primera vez tu archivo de sesión OAuth de Qobuz (`data/credentials.json`).

### 1. Requisitos
- **Python 3.12** *(evita Python 3.13+, ya que eliminó el módulo estándar `audioop` usado por `discord.py`)*.
- **FFmpeg** instalado. En Windows puedes instalar ambos con un solo comando en PowerShell:
  ```powershell
  winget install Python.Python.3.12 Gyan.FFmpeg
  ```

### 2. Clonar e instalar
```powershell
git clone https://github.com/Truder3105/BotQobuz-Discord.git
cd BotQobuz-Discord

python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt

Copy-Item .env.example .env
```
Abre `.env` y completa `DISCORD_BOT_TOKEN`, `OWNER_DISCORD_ID` y `DISCORD_GUILD_ID`.

### 3. Iniciar sesión en Qobuz (una sola vez) y arrancar
1. Ejecuta [`iniciar_bot.bat`](iniciar_bot.bat) (o `.\.venv\Scripts\python app.py`).
2. Abre **`http://localhost:8689`** en tu navegador e inicia sesión con tu cuenta de Qobuz.
3. Se guardará tu sesión en `data/credentials.json` y el altavoz quedará registrado en **Qobuz Cloud**.
4. Conéctate a un canal de voz en Discord, selecciona **BotQobuz Discord** en tu app de Qobuz ¡y dale Play!

---

## ☁️ Opción 2: Hosting Gratis 24/7 en la Nube (`bot-hosting.net` / Pterodactyl)

Este repositorio incluye [`app.py`](app.py), [`requirements.txt`](requirements.txt) y optimización de memoria para funcionar **24/7 gratis con tu PC apagada** dentro de los **256 MB de RAM** de [bot-hosting.net](https://bot-hosting.net/) o cualquier panel Pterodactyl.

### 1. Configurar el despliegue desde GitHub
1. Crea un despliegue de **Python** en `bot-hosting.net`.
2. En **Configuración → Inicio**:
   - **Versión de ejecución:** `Python 3.12` *(incluye `ffmpeg` y `libopus` preinstalados)*.
   - **Archivo de entrada:** `app.py`
3. En **Configuración → GitHub**, vincula el repositorio `Truder3105/BotQobuz-Discord` (rama `main`) y haz *Pull*.
4. Inicia el servidor una vez en **Consola** para que instale automáticamente los paquetes de `requirements.txt`.

### 2. Subir tus credenciales de forma privada
Gracias a [`.gitignore`](.gitignore), tus claves **solo viven en tu contenedor privado** y no se borran al actualizar código:
1. En la pestaña **Archivos**, sube en la raíz tu archivo `.env`.
2. Entra en la carpeta **`data/`** y sube tu `credentials.json` *(generado en tu PC al autenticarte en `:8689`, o define `QOBUZ_USER_ID` y `QOBUZ_AUTH_TOKEN` dentro de `.env`)*.

### 3. Habilitar YouTube (`/play`) sin bloqueo anti-bot en la nube
YouTube bloquea descargas anónimas desde IPs de centros de datos. Para que `/play` funcione 24/7 durante meses:
1. Instala en Chrome o Edge la extensión [**Get cookies.txt LOCALLY**](https://chromewebstore.google.com/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc) y actívala para ventanas **InPrivate / Incógnito**.
2. Abre una ventana **InPrivate** (`Ctrl + Shift + N`), entra a `https://www.youtube.com` e inicia sesión *(se recomienda usar una cuenta de Google secundaria)*.
3. En esa **misma pestaña**, entra a `https://www.youtube.com/robots.txt`.
4. Haz clic en la extensión → **Export** y guarda el archivo como **`youtube_cookies.txt`**.
5. **Cierra la ventana InPrivate de inmediato** *(sin cerrar sesión en YouTube; así las cookies quedan congeladas y no rotan)*.
6. Sube `youtube_cookies.txt` dentro de **`data/`** en la pestaña **Archivos** y pulsa **Reiniciar**.

---

## 🐳 Opción 3: Despliegue 24/7 con Docker (VPS / Raspberry Pi / Home Server)

Incluye [`Dockerfile`](Dockerfile) y [`docker-compose.yml`](docker-compose.yml) compatibles con `x86_64` y `ARM64` (Oracle Cloud Always Free, Hetzner, DigitalOcean, Raspberry Pi, Coolify):

```bash
git clone https://github.com/Truder3105/BotQobuz-Discord.git
cd BotQobuz-Discord

cp .env.example .env
# Copia tu .env y opcionalmente data/credentials.json + data/youtube_cookies.txt

docker compose up -d --build
docker compose logs -f
```

> 🔐 **Seguridad del puerto Web OAuth:** [`docker-compose.yml`](docker-compose.yml) expone `8689` únicamente en `127.0.0.1:8689`. Para autenticarte por primera vez en un VPS remoto, abre un túnel SSH (`ssh -L 8689:127.0.0.1:8689 usuario@IP_SERVIDOR`) y visita `http://localhost:8689`.

---

## ⚙️ Variables de Configuración (`.env`)

| Variable | Obligatoria | Por defecto | Descripción |
| :--- | :---: | :---: | :--- |
| `DISCORD_BOT_TOKEN` | ✅ | — | Token del bot obtenido en Discord Developer Portal. |
| `OWNER_DISCORD_ID` | ✅ | — | Tu ID numérico de usuario en Discord (autoriza el uso de Qobuz). |
| `DISCORD_GUILD_ID` | Opcional | Vacío | ID de tu servidor para sincronizar los Slash Commands al instante. |
| `QOBUZ_CONNECT_NAME` | Opcional | `BotQobuz Discord` | Nombre con el que aparece el altavoz en tu app de Qobuz. |
| `QOBUZ_DEVICE_TYPE` | Opcional | `speaker` | Icono en Qobuz (`speaker`, `headphones`, `streamer`, `computer`, `soundbar`, `tv`, `cast`, `mobile`). |
| `QOBUZ_MAX_QUALITY` | Opcional | `6` | `5` = MP3 320k · `6` = FLAC CD 16/44.1 *(recomendado para Discord 48kHz)* · `7` = Hi-Res 96kHz · `27` = Hi-Res 192kHz. |
| `QOBUZ_ALLOW_OTHERS_WHEN_OWNER_PRESENT` | Opcional | `true` | Permite que otros miembros en tu mismo canal usen `/playqobuz` mientras tú estés dentro. |
| `QOBUZ_CLOUD_CONNECT` | Opcional | `true` | Auto-registro directo en Qobuz Cloud (`TCP 443`) sin depender de mDNS local. |
| `QOBUZ_USER_ID` / `QOBUZ_AUTH_TOKEN` | Opcional | Vacío | Alternativa para pasar tu sesión de Qobuz por variables en vez de `data/credentials.json`. |
| `WEBUI_PORT` | Opcional | `8689` | Puerto local del panel web de inicio de sesión OAuth de Qobuz. |

---

## ❓ Preguntas Frecuentes (FAQ)

<details>
<summary><b>El bot entra al canal y se ilumina en verde al hablar, pero no se escucha nada</b></summary>

Instala siempre las dependencias con `pip install -r requirements.txt` sobre **Python 3.12**. `discord.py 2.7.1` requiere `davey>=0.1.0,<0.2.0` para el cifrado de voz DAVE E2EE; `davey 0.2.0` cambia la transición de claves MLS y produce audio silencioso. Este repositorio ya fija la versión exacta.
</details>

<details>
<summary><b>¿Puedo tener el bot abierto en mi PC y en la nube al mismo tiempo?</b></summary>

No con el mismo `DISCORD_BOT_TOKEN` ni el mismo `QOBUZ_CONNECT_NAME`: dos instancias simultáneas competirían por la voz de Discord y la sesión de Qobuz Connect. Detén la instancia local cuando dejes corriendo la versión 24/7 en la nube.
</details>

<details>
<summary><b>¿Cómo verifico que todo mi entorno esté sano antes de conectarme?</b></summary>

Ejecuta el autodiagnóstico integrado o los tests unitarios:
```bash
python -m bot.main --check
python -m pytest -v
```
</details>

---

## 🤝 Créditos y Licencia

- Construido sobre [discord.py](https://github.com/Rapptz/discord.py), [qobuz-proxy](https://github.com/leolobato/qobuz-proxy), [yt-dlp](https://github.com/yt-dlp/yt-dlp) y [quickjs-ng](https://github.com/quickjs-ng/quickjs).
- Distribuido bajo la licencia **[MIT](LICENSE)**.

<div align="center">

### ⭐ ¿Te fue útil BotQobuz Discord?
Si este proyecto te ayuda a disfrutar tu música en alta calidad con tus amigos en Discord, **¡regálale una estrella (`⭐ Star`) arriba a la derecha en GitHub!**

</div>
