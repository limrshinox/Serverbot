"""Einstellungen aus der .env und alle Dateipfade."""

import os
from pathlib import Path

from dotenv import load_dotenv

ORDNER = Path(__file__).resolve().parent
VERSION = "0"  # setzt bot.py
VERSION_ADRESSE = "https://raw.githubusercontent.com/limrshinox/Serverbot/main/version.json"

MERKDATEI = ORDNER / "live.json"  # merkt sich, welche Live-Nachrichten es gibt
WARNDATEI = ORDNER / "warnungen.json"  # merkt sich Warnkanal und offene Warnungen

load_dotenv(ORDNER / ".env", encoding="utf-8-sig")
HEIMDATEI = ORDNER / "heim.json"  # der Discord-Server, der die Homelab-Daten sehen darf
SERVERDATEI = ORDNER / "server.json"  # Begrüßung, Auto-Rolle und Mod-Protokoll je Server
SOUNDORDNER = ORDNER / "sounds"  # umgewandelte Sounds und ihre Liste
BEFEHLSDATEI = ORDNER / "befehle.json"  # was zuletzt bei Discord angemeldet wurde
UPDATEDATEI = ORDNER / "update.json"  # gibt es nur, bis ein Update sich bewährt hat
VERLAUFDATEI = ORDNER / "verlauf.db"  # Messwerte der letzten Tage


def einstellung(name: str, standard: str = "") -> str:
    return os.getenv(name, standard).strip()


def zahl(name: str, standard: int) -> int:
    try:
        return int(einstellung(name) or standard)
    except ValueError:
        print(f"{name} in der .env ist keine Zahl, ich nehme {standard}.")
        return standard


TOKEN = einstellung("DISCORD_TOKEN")
SERVER_NAME = einstellung("SERVER_NAME", "Mein Server")
PVE_URL = einstellung("PROXMOX_URL").rstrip("/")
PVE_NODE = einstellung("PROXMOX_NODE")
PVE_TOKEN = einstellung("PROXMOX_TOKEN")
PVE_FINGERPRINT = einstellung("PROXMOX_FINGERPRINT")

WARN_PLATTE = zahl("WARN_PLATTE", 90)  # Prozent
WARN_RAM = zahl("WARN_RAM", 90)  # Prozent
BERICHT_STUNDE = zahl("BERICHT_STUNDE", 8)  # Uhr
WARN_TEMP = zahl("WARN_TEMP", 80)  # Grad, der Pi 5 wird ab etwa 80 Grad langsamer
WEB_PORT = zahl("WEB_PORT", 8080)
WAECHTER_URL = einstellung("WAECHTER_URL")  # Adresse von healthchecks.io
BACKUP_SPEICHER = einstellung("BACKUP_SPEICHER")  # leer = der mit dem meisten Platz


def lies_dienste(text: str) -> list[tuple[str, str]]:
    """Macht aus 'Jellyfin=http://...; Foto=http://...' eine Liste."""
    dienste = []
    for teil in text.split(";"):
        name, trenner, adresse = teil.partition("=")
        if trenner and name.strip() and adresse.strip():
            dienste.append((name.strip(), adresse.strip()))
    return dienste


DIENSTE = lies_dienste(einstellung("DIENSTE"))
