<div align="center">

<img src="docs/assets/social-preview.png" alt="BotQobuz Discord Banner" width="100%" />

<br />

### 🌐 **🇬🇧 English** · [🇪🇸 **Leer en Español (README.es.md)**](README.es.md)

[![Release](https://img.shields.io/github/v/release/Truder3105/BotQobuz-Discord?color=F5C542&label=Release)](https://github.com/Truder3105/BotQobuz-Discord/releases)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![discord.py 2.7 + DAVE E2EE](https://img.shields.io/badge/discord.py-2.7%20(DAVE%20E2EE)-5865F2?logo=discord&logoColor=white)](https://github.com/Rapptz/discord.py)
[![Qobuz Connect Hi-Res](https://img.shields.io/badge/Qobuz%20Connect-FLAC%2024--bit%2F192kHz-0070F3)](https://www.qobuz.com/)
[![Free Cloud 256MB Ready](https://img.shields.io/badge/Free%20Cloud-256MB%20RAM%20Ready-10B981)](https://bot-hosting.net/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![GitHub Stars](https://img.shields.io/github/stars/Truder3105/BotQobuz-Discord?style=social)](https://github.com/Truder3105/BotQobuz-Discord/stargazers)

**Turn your Discord bot into a real-time Qobuz Connect receiver (Hi-Res FLAC up to 24-bit/192 kHz), combined with `/playqobuz` catalog search and 24/7 YouTube (`/play`) playback.**

</div>

---

## 📸 Live Preview

<table>
  <tr>
    <th width="55%">🟦 Native Qobuz Connect Output (Desktop & Mobile)</th>
    <th width="45%">🎛️ Rich Discord Now-Playing & Controls</th>
  </tr>
  <tr>
    <td align="center">
      <img src="docs/assets/qobuz-connect-desktop.png" alt="Qobuz Connect selecting BotQobuz Discord in Hi-Res" width="100%" />
      <br />
      <sub>Automatically appears on Windows, macOS, Android, iOS, and Web via Qobuz Cloud (port 443) — no shared local Wi-Fi/LAN required.</sub>
    </td>
    <td align="center">
      <img src="docs/assets/discord-live-embeds.png" alt="Discord Now Playing embeds for Qobuz Connect and /playqobuz" width="100%" />
      <br />
      <sub>Supports live Qobuz Connect (<code>🟦</code>), direct <code>/playqobuz</code> search (<code>💠</code>), free <code>/play</code> YouTube (<code>🔴</code>), and two-way playback controls.</sub>
    </td>
  </tr>
</table>

---

## ✨ Key Features

- 🟦 **Real-Time Qobuz Connect Cloud Receiver (WSS `443` + mDNS):** Shows up directly inside the *"Choose your audio output"* menu in the official **Qobuz Desktop (Windows/macOS), Android, iOS, and Web** apps — even when hosted remotely on a cloud server. Control tracks, queues, scrubbing (*seek*), and volume live from your Qobuz app.
- 💠 **`/playqobuz` with Live Autocomplete:** Search tracks or paste Qobuz links right inside Discord in **FLAC Lossless / Hi-Res quality (up to 24-bit / 192 kHz)**.
- 🔴 **`/play` (24/7 YouTube for Everyone):** Open to every server member even when the Qobuz account owner is offline. Powered by an in-process **`quickjs-ng` (~3 MB RAM)** JS challenge solver + persistent disk player cache so searches resolve in ~2 seconds even inside **256 MB RAM** free cloud containers.
- 🔒 **Automatic Qobuz Account Protection:** Qobuz Connect and `/playqobuz` only stream while the owner (`OWNER_DISCORD_ID`) is inside the voice channel. The moment the owner leaves voice, the bot automatically pauses Qobuz and purges queued Qobuz tracks while **keeping YouTube tracks playing uninterrupted for everyone else**.
- 🔐 **Discord DAVE (MLS E2EE) Voice Encryption:** 100% compatible with Discord's mandatory end-to-end encrypted voice protocol (`discord.py 2.7` + `davey 0.1.x` + `PyNaCl`).

---

## 🏗️ Architecture

```mermaid
flowchart LR
    subgraph Sources["Audio Sources"]
        QC["🟦 Official Qobuz App\n(Desktop / Android / iOS / Web)"]
        QS["💠 /playqobuz\n(FLAC / Hi-Res Catalog)"]
        YT["🔴 /play\n(YouTube + QuickJS-NG)"]
    end

    subgraph Core["BotQobuz Discord (Python 3.12 Asyncio)"]
        CR["☁️ QobuzCloudAutoRegistrar\n(WSS Port 443)"]
        AM["🎛️ AudioManager\n(Live Priority + Hybrid Queue\n+ Owner Presence Guard)"]
        FF["⚡ FFmpeg -> Opus 48 kHz"]
    end

    subgraph Discord["Discord Server"]
        VC["🔊 Voice Channel\n(DAVE E2EE Encrypted)"]
    end

    QC <-->|"Qobuz Connect"| CR
    CR --> AM
    QS --> AM
    YT --> AM
    AM --> FF --> VC
```

---

## 🎛️ Slash Commands

| Command | Access | Description |
| :--- | :--- | :--- |
| `/play <query or URL>` | Everyone | Search and play/enqueue any song or URL from **YouTube**. |
| `/playqobuz <query or URL>` | Owner *(or members with owner in channel)* | Search **Qobuz** with live autocomplete and stream in FLAC / Hi-Res. |
| `/nowplaying` | Everyone | Show the current track card with cover art, source badge (`🟦`/`💠`/`🔴`), audio quality, and progress bar. |
| `/queue` | Everyone | List the currently playing track and upcoming queue items (Qobuz & YouTube). |
| `/pause` / `/resume` | Everyone | Pause or resume either the hybrid queue or an active live Qobuz Connect stream. |
| `/skip` | Everyone | Skip to the next queued song or advance to the next track in your Qobuz app. |
| `/stop` | Everyone | Stop playback and clear the queue. |
| `/join` / `/leave` | Everyone | Manually join or leave your voice channel. |
| `/qobuzstatus` | Everyone | Check **Qobuz Cloud (`☁️`)** link status, OAuth session, and owner voice presence. |

> 💡 **Discord Bitrate Tip:** Edit your Discord voice channel settings and raise the **Bitrate** slider to the maximum allowed by your server (`96 kbps` free, or `128`–`384 kbps` on boosted servers) for the cleanest Opus encoding from Qobuz FLAC streams.

---

## 🛠️ Prerequisite: Create Your Discord Bot (2 minutes)

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications) and click **New Application**.
2. Open the **Bot** tab, click **Reset Token**, and copy your **`DISCORD_BOT_TOKEN`**. *(No Privileged Gateway Intents are required).*
3. Open **OAuth2 → URL Generator**:
   - **Scopes:** `bot` and `applications.commands`.
   - **Bot Permissions:** `View Channels`, `Connect`, `Speak`, `Send Messages`, `Embed Links`.
4. Open the generated URL to invite the bot to your Discord server.
5. Enable *Developer Mode* in Discord (*Settings → Advanced*), right-click your profile to copy your **`OWNER_DISCORD_ID`**, and right-click your server icon to copy **`DISCORD_GUILD_ID`**.

---

## 🚀 Option 1: Run Locally (Windows / Linux / macOS)

Great for instant local playback and generating your one-time Qobuz OAuth session file (`data/credentials.json`).

### 1. Requirements
- **Python 3.12** *(avoid Python 3.13+, which removed standard library `audioop` required by `discord.py` voice)*.
- **FFmpeg** installed. On Windows, install both in one PowerShell command:
  ```powershell
  winget install Python.Python.3.12 Gyan.FFmpeg
  ```

### 2. Clone & install
```powershell
git clone https://github.com/Truder3105/BotQobuz-Discord.git
cd BotQobuz-Discord

python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt

Copy-Item .env.example .env
```
Edit `.env` with your `DISCORD_BOT_TOKEN`, `OWNER_DISCORD_ID`, and `DISCORD_GUILD_ID`.

### 3. Link Qobuz once & start
1. Run [`iniciar_bot.bat`](iniciar_bot.bat) (or `python app.py`).
2. Visit **`http://localhost:8689`** in your browser and sign in to Qobuz.
3. Your token is saved locally to `data/credentials.json` and the speaker auto-registers on **Qobuz Cloud**.
4. Join a Discord voice channel, select **BotQobuz Discord** in your Qobuz app, and press Play!

---

## ☁️ Option 2: Free 24/7 Cloud Hosting (`bot-hosting.net` / Pterodactyl)

Includes [`app.py`](app.py), [`requirements.txt`](requirements.txt), and memory optimizations to run **24/7 for free with your PC turned off** inside [bot-hosting.net](https://bot-hosting.net/) (**256 MB RAM** tier) or any Pterodactyl panel.

### 1. Connect the GitHub repository
1. Create a **Python** deployment on `bot-hosting.net`.
2. Under **Configuration → Startup**:
   - **Runtime Version:** `Python 3.12` *(ships with `ffmpeg` and `libopus` preinstalled)*.
   - **Entry File:** `app.py`
3. Under **Configuration → GitHub**, connect `Truder3105/BotQobuz-Discord` (`main` branch) and pull.
4. Start the server once in **Console** so it installs all dependencies from `requirements.txt`.

### 2. Upload your private credentials
Because [`.gitignore`](.gitignore) excludes `.env` and `data/`, your credentials **stay strictly inside your private container** and survive future Git pulls:
1. In the **Files** tab, upload your `.env` file to the root directory.
2. Open the **`data/`** folder and upload your `credentials.json` *(generated locally at `:8689`, or set `QOBUZ_USER_ID` and `QOBUZ_AUTH_TOKEN` directly inside `.env`)*.

### 3. Enable 24/7 YouTube (`/play`) on datacenter IPs
YouTube blocks anonymous requests from shared cloud datacenter IPs. Use this **Incognito freeze workflow** so your cookies don't rotate or expire:
1. Install [**Get cookies.txt LOCALLY**](https://chromewebstore.google.com/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc) in Chrome/Edge and allow it in **Incognito / InPrivate**.
2. Open an **Incognito / InPrivate** window (`Ctrl + Shift + N`), go to `https://www.youtube.com`, and sign in *(a secondary Google account is recommended)*.
3. In that **exact same tab**, navigate to `https://www.youtube.com/robots.txt`.
4. Click the extension → **Export**, and save the file as **`youtube_cookies.txt`**.
5. **Close the Incognito window immediately** *(without logging out; this freezes the session tokens so they stay valid for months)*.
6. Upload `youtube_cookies.txt` inside **`data/`** in your panel's **Files** tab and click **Restart**.

---

## 🐳 Option 3: 24/7 Docker Deployment (VPS / Raspberry Pi / Home Server)

Multi-arch [`Dockerfile`](Dockerfile) and [`docker-compose.yml`](docker-compose.yml) ready for `x86_64` and `ARM64` (Oracle Cloud Always Free, Hetzner, DigitalOcean, Raspberry Pi, Coolify):

```bash
git clone https://github.com/Truder3105/BotQobuz-Discord.git
cd BotQobuz-Discord

cp .env.example .env
# Add your .env and optionally data/credentials.json + data/youtube_cookies.txt

docker compose up -d --build
docker compose logs -f
```

> 🔐 **Web OAuth Port Security:** [`docker-compose.yml`](docker-compose.yml) binds port `8689` exclusively to `127.0.0.1:8689`. To sign in for the first time on a remote VPS, open an SSH tunnel (`ssh -L 8689:127.0.0.1:8689 user@SERVER_IP`) and open `http://localhost:8689`.

---

## ⚙️ Environment Variables (`.env`)

| Variable | Required | Default | Description |
| :--- | :---: | :---: | :--- |
| `DISCORD_BOT_TOKEN` | ✅ | — | Bot token from the Discord Developer Portal. |
| `OWNER_DISCORD_ID` | ✅ | — | Your numeric Discord User ID (authorizes Qobuz playback). |
| `DISCORD_GUILD_ID` | Optional | Empty | Guild ID for instant Slash Command sync. |
| `QOBUZ_CONNECT_NAME` | Optional | `BotQobuz Discord` | Speaker name displayed inside Qobuz apps. |
| `QOBUZ_DEVICE_TYPE` | Optional | `speaker` | Qobuz device icon (`speaker`, `headphones`, `streamer`, `computer`, `soundbar`, `tv`, `cast`, `mobile`). |
| `QOBUZ_MAX_QUALITY` | Optional | `6` | `5` = MP3 320k · `6` = FLAC CD 16/44.1 *(recommended for Discord 48kHz)* · `7` = Hi-Res 96kHz · `27` = Hi-Res 192kHz. |
| `QOBUZ_ALLOW_OTHERS_WHEN_OWNER_PRESENT` | Optional | `true` | Allow other members in your voice channel to run `/playqobuz` while you are present. |
| `QOBUZ_CLOUD_CONNECT` | Optional | `true` | Direct Qobuz Cloud registration (`TCP 443`) without relying on local mDNS. |
| `QOBUZ_USER_ID` / `QOBUZ_AUTH_TOKEN` | Optional | Empty | Optional env-var alternative to `data/credentials.json`. |
| `WEBUI_PORT` | Optional | `8689` | Local HTTP port for the one-time Qobuz OAuth login UI. |

---

## ❓ Troubleshooting (FAQ)

<details>
<summary><b>The bot joins voice and lights up green, but no audio is heard</b></summary>

Make sure you installed dependencies via `pip install -r requirements.txt` on **Python 3.12**. `discord.py 2.7.1` specifically requires `davey>=0.1.0,<0.2.0` for Discord DAVE E2EE voice encryption; `davey 0.2.0` alters MLS ratchet transitions and causes silent frames. This repository pins the compatible version automatically.
</details>

<details>
<summary><b>Can I run the bot on my PC and in the cloud at the same time?</b></summary>

Not with the same `DISCORD_BOT_TOKEN` and `QOBUZ_CONNECT_NAME`: running two instances simultaneously will cause them to fight over the Discord voice gateway and Qobuz Connect session. Stop your local instance while the 24/7 cloud deployment is running.
</details>

<details>
<summary><b>How do I run self-checks and unit tests?</b></summary>

```bash
python -m bot.main --check
python -m pytest -v
```
</details>

---

## 🤝 Credits & License

- Built upon [discord.py](https://github.com/Rapptz/discord.py), [qobuz-proxy](https://github.com/leolobato/qobuz-proxy), [yt-dlp](https://github.com/yt-dlp/yt-dlp), and [quickjs-ng](https://github.com/quickjs-ng/quickjs).
- Licensed under the **[MIT License](LICENSE)**.

<div align="center">

### ⭐ Enjoying BotQobuz Discord?
If this project helps you stream lossless music with friends on Discord, **please give it a star (`⭐ Star`) at the top-right of this repository!**

</div>
