"""
Punto de entrada raíz para paneles Pterodactyl (bot-hosting.net, Wispbyte, etc.).

Permite iniciar el bot directamente cuando el panel ejecuta `python app.py`.
"""

from bot.main import cli_main

if __name__ == "__main__":
    cli_main()
