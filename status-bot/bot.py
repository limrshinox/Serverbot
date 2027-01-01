"""Overwatch, Discord-Bot für ein Homelab. Startet den Bot.

Aufbau: konfig (Einstellungen), datenbank, pve (Werte vom Server),
laufwerke (USB-Stick), ueberwachung (Warnungen),
kern (der Bot selbst), homelab, moderation, gemeinschaft und soundbefehle (die Befehle),
web (Weboberfläche), sicherung, versionen und ruecknahme (Updates).
"""

import asyncio
import logging
import sys

import aiohttp
import discord

import datenbank
import konfig
import ruecknahme

VERSION = "1.3"  # muss hier stehen, die Update-Funktion liest sie aus dieser Datei
konfig.VERSION = VERSION


def main() -> None:
    if ruecknahme.update_zuruecknehmen():
        sys.exit("Die vorherige Version ist wieder da. Der Bot startet neu.")
    if not konfig.TOKEN:
        sys.exit("In der Datei .env fehlt der DISCORD_TOKEN.")
    if konfig.PVE_URL and not (konfig.PVE_NODE and konfig.PVE_TOKEN and konfig.PVE_FINGERPRINT):
        sys.exit("Für Proxmox müssen alle vier PROXMOX-Zeilen in der .env ausgefüllt sein.")
    import kern  # erst hier, damit eine kaputte Version vorher zurückgenommen wird

    try:
        logging.getLogger("discord").addHandler(datenbank.FehlerSammler(logging.WARNING))
        kern.bot.run(konfig.TOKEN)
    except (aiohttp.ClientConnectionError, asyncio.TimeoutError, discord.DiscordServerError) as fehler:
        ruecknahme.kein_netz()
        sys.exit(f"Discord ist nicht erreichbar: {type(fehler).__name__}")
    except discord.LoginFailure:
        ruecknahme.kein_netz()
        sys.exit("Discord lehnt den Token ab. Bitte in der .env prüfen.")


if __name__ == "__main__":
    main()
