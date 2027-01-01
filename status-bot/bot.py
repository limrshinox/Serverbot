"""Discord-Bot, der Laufzeit und Auslastung eines Servers anzeigt.

Ohne Proxmox-Angaben in der .env zeigt er die Werte des Rechners, auf dem er läuft.
Mit Proxmox-Angaben fragt er die Werte direkt beim Proxmox-Server ab.
"""

import array
import asyncio
import base64
import hashlib
import io
import json
import logging
import os
import random
import re
import secrets
import shutil
import socket
import sqlite3
import sys
import time
import traceback
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import aiohttp
import discord
import psutil
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv
from yarl import URL

import sicherung
import web

ORDNER = Path(__file__).resolve().parent
VERSION = "1.1"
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


# ---------- Werte abfragen ----------


@dataclass
class Status:
    laufzeit: float  # Sekunden
    cpu: float  # Prozent
    ram_belegt: float  # Bytes
    ram_gesamt: float
    platte_belegt: float
    platte_gesamt: float


def status_dieser_rechner() -> Status:
    ram = psutil.virtual_memory()
    platte = psutil.disk_usage(ORDNER.anchor)
    return Status(
        laufzeit=time.time() - psutil.boot_time(),
        cpu=psutil.cpu_percent(interval=1),
        ram_belegt=ram.total - ram.available,
        ram_gesamt=ram.total,
        platte_belegt=platte.used,
        platte_gesamt=platte.total,
    )


def eigene_temperatur() -> float | None:
    """Temperatur des Geräts, auf dem der Bot läuft. None, wenn es keine meldet."""
    try:
        return int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000
    except (OSError, ValueError):
        return None


async def proxmox(
    session: aiohttp.ClientSession,
    methode: str,
    pfad: str,
    *,
    sekunden: int = 8,
    **daten: str,
):
    """Schickt eine Anfrage an Proxmox, pfad beginnt nach /nodes/NAME/."""
    # Proxmox nutzt ein selbst erstelltes Zertifikat. Der Fingerabdruck stellt
    # sicher, dass der Bot wirklich mit deinem Server spricht.
    fingerabdruck = aiohttp.Fingerprint(bytes.fromhex(PVE_FINGERPRINT.replace(":", "")))
    async with session.request(
        methode,
        URL(f"{PVE_URL}/api2/json/nodes/{PVE_NODE}/{pfad}", encoded=True),
        headers={"Authorization": f"PVEAPIToken={PVE_TOKEN}"},
        data=daten or None,
        timeout=aiohttp.ClientTimeout(total=sekunden),
        ssl=fingerabdruck,
    ) as antwort:
        antwort.raise_for_status()
        return (await antwort.json())["data"]


async def status_proxmox(session: aiohttp.ClientSession) -> Status:
    daten = await proxmox(session, "GET", "status")
    return Status(
        laufzeit=daten["uptime"],
        cpu=daten["cpu"] * 100,
        ram_belegt=daten["memory"]["used"],
        ram_gesamt=daten["memory"]["total"],
        platte_belegt=daten["rootfs"]["used"],
        platte_gesamt=daten["rootfs"]["total"],
    )


async def hole_status(session: aiohttp.ClientSession) -> Status:
    if PVE_URL:
        return await status_proxmox(session)
    return await asyncio.to_thread(status_dieser_rechner)


def lies_dienste(text: str) -> list[tuple[str, str]]:
    """Macht aus 'Jellyfin=http://...; Foto=http://...' eine Liste."""
    dienste = []
    for teil in text.split(";"):
        name, trenner, adresse = teil.partition("=")
        if trenner and name.strip() and adresse.strip():
            dienste.append((name.strip(), adresse.strip()))
    return dienste


DIENSTE = lies_dienste(einstellung("DIENSTE"))


async def dienst_laeuft(session: aiohttp.ClientSession, adresse: str) -> bool:
    try:
        async with session.get(adresse) as antwort:
            return antwort.status < 500
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return False


# ---------- Anzeige ----------


def text_laufzeit(sekunden: float) -> str:
    minuten = int(sekunden) // 60
    tage, minuten = divmod(minuten, 24 * 60)
    stunden, minuten = divmod(minuten, 60)
    teile = []
    if tage:
        teile.append(f"{tage} Tag" if tage == 1 else f"{tage} Tage")
    if tage or stunden:
        teile.append(f"{stunden} Std.")
    teile.append(f"{minuten} Min.")
    return " ".join(teile)


JAHR = 365 * 86400


def text_tierzeit(sekunden: float) -> str:
    jahre, rest = divmod(int(sekunden), JAHR)
    if not jahre:
        return text_laufzeit(rest)
    tage = rest // 86400
    text = f"{jahre} Jahr" if jahre == 1 else f"{jahre} Jahre"
    return text + (f" {tage} Tag" if tage == 1 else f" {tage} Tage")


def text_hundejahre(sekunden: float) -> str:
    """Faustregel: Ein Jahr sind sieben Hundejahre."""
    return text_tierzeit(sekunden * 7)


def text_katzenjahre(sekunden: float) -> str:
    """Faustregel: Das erste Jahr zählt 15, das zweite 9 und jedes weitere 4 Katzenjahre."""
    erstes = min(sekunden, JAHR)
    zweites = min(max(sekunden - JAHR, 0), JAHR)
    weitere = max(sekunden - 2 * JAHR, 0)
    return text_tierzeit(erstes * 15 + zweites * 9 + weitere * 4)


def balken(prozent: float) -> str:
    voll = max(0, min(10, round(prozent / 10)))
    return f"`{'█' * voll}{'░' * (10 - voll)}` {prozent:.0f} %"


def text_speicher(belegt: float, gesamt: float) -> str:
    gb = 1024**3
    prozent = belegt / gesamt * 100 if gesamt else 0
    zahlen = f"{belegt / gb:.1f} von {gesamt / gb:.1f} GB".replace(".", ",")
    return f"{balken(prozent)}\n{zahlen}"


async def baue_anzeige(session: aiohttp.ClientSession) -> discord.Embed:
    dienste = asyncio.gather(*(dienst_laeuft(session, url) for _, url in DIENSTE))
    try:
        s = await hole_status(session)
    except Exception as fehler:  # der Bot soll bei jedem Abfragefehler weiterlaufen
        hinweis(f"Serverabfrage fehlgeschlagen: {type(fehler).__name__}: {fehler}")
        anzeige = discord.Embed(
            title=f"🔴 {SERVER_NAME}",
            description="Der Server antwortet nicht.",
            color=discord.Color.red(),
        )
    else:
        anzeige = discord.Embed(
            title=f"🟢 {SERVER_NAME}", color=discord.Color.green()
        )
        anzeige.add_field(
            name="Läuft seit",
            value=f"{text_laufzeit(s.laufzeit)}\n🐶 In Hundejahren: {text_hundejahre(s.laufzeit)}\n"
            f"🐱 In Katzenjahren: {text_katzenjahre(s.laufzeit)}",
            inline=False,
        )
        anzeige.add_field(name="Prozessor", value=balken(s.cpu), inline=False)
        anzeige.add_field(
            name="Arbeitsspeicher",
            value=text_speicher(s.ram_belegt, s.ram_gesamt),
            inline=False,
        )
        anzeige.add_field(
            name="Systemplatte",
            value=text_speicher(s.platte_belegt, s.platte_gesamt),
            inline=False,
        )

    ergebnisse = await dienste
    if DIENSTE:
        zeilen = [
            f"{'🟢' if laeuft else '🔴'} {name}"
            for (name, _), laeuft in zip(DIENSTE, ergebnisse)
        ]
        anzeige.add_field(name="Dienste", value="\n".join(zeilen)[:1024], inline=False)
    anzeige.set_footer(text="Zuletzt geprüft")
    anzeige.timestamp = discord.utils.utcnow()
    return anzeige


# ---------- Warnungen ----------


class Warnungen:
    """Merkt sich, was gerade nicht stimmt, und meldet nur Veränderungen."""

    def __init__(self) -> None:
        self.kanal: int | None = None
        self.aktiv: set[str] = set()  # Probleme, die schon gemeldet sind
        self.offen: list[str] = []  # Meldungen, die noch gesendet werden müssen
        self.letzter_bericht: float = 0
        self.befunde: list[str] = []  # Probleme aus dem letzten Morgenbericht
        self.zaehler: dict[str, int] = {}
        self.pi_gemeldet: float = 0  # wann zuletzt auf Pi-Updates hingewiesen wurde
        self.version_gemeldet = ""
        self.pi_sicherheit: list[str] = []  # schon gemeldete Sicherheitsupdates

    def laden(self) -> None:
        if not WARNDATEI.exists():
            return
        try:
            daten = json.loads(WARNDATEI.read_text(encoding="utf-8"))
        except ValueError:
            print("warnungen.json ist beschädigt. Bitte /warnungen neu einstellen.")
            return
        self.kanal = daten.get("kanal")
        self.aktiv = set(daten.get("aktiv", []))
        self.offen = daten.get("offen", [])
        self.letzter_bericht = daten.get("letzter_bericht", 0)
        self.befunde = daten.get("befunde", [])
        self.pi_gemeldet = daten.get("pi_gemeldet", 0)
        self.pi_sicherheit = daten.get("pi_sicherheit", [])
        self.version_gemeldet = daten.get("version_gemeldet", "")

    def speichern(self) -> None:
        daten = {
            "kanal": self.kanal,
            "aktiv": sorted(self.aktiv),
            "offen": self.offen,
            "letzter_bericht": self.letzter_bericht,
            "befunde": self.befunde,
            "pi_gemeldet": self.pi_gemeldet,
            "pi_sicherheit": self.pi_sicherheit,
            "version_gemeldet": self.version_gemeldet,
        }
        WARNDATEI.write_text(json.dumps(daten, ensure_ascii=False), encoding="utf-8")

    def melde(self, was: str, schlecht: bool, warnung: str, entwarnung: str, minuten: int = 3) -> None:
        """Warnt erst, wenn das Problem mehrere Minuten am Stück besteht."""
        if schlecht:
            self.zaehler[was] = self.zaehler.get(was, 0) + 1
            if was in self.aktiv or self.zaehler[was] < minuten:
                return
            self.aktiv.add(was)
            self.offen.append(f"⚠️ {warnung}")
            protokoll("warnung", warnung)
        else:
            self.zaehler.pop(was, None)
            if was not in self.aktiv:
                return
            self.aktiv.discard(was)
            self.offen.append(f"✅ {entwarnung}")
            protokoll("gut", entwarnung)
        self.speichern()

    def melde_prozent(self, was: str, name: str, prozent: float, grenze: int, minuten: int = 3) -> None:
        # Entwarnung erst 3 Prozent unter der Grenze, sonst springt es hin und her
        ab = grenze - 3 if was in self.aktiv else grenze
        self.melde(
            was,
            prozent >= ab,
            f"**{name}** ist zu {prozent:.0f} % voll.",
            f"**{name}** ist wieder bei {prozent:.0f} %.",
            minuten,
        )

    def bericht_faellig(self, jetzt: datetime) -> bool:
        heute = jetzt.replace(hour=BERICHT_STUNDE % 24, minute=0, second=0, microsecond=0)
        return jetzt >= heute and self.letzter_bericht < heute.timestamp()


async def pruefe_werte(session: aiohttp.ClientSession, warn: Warnungen) -> None:
    grad = eigene_temperatur()
    if grad is not None:
        warn.melde(
            "temperatur",
            grad >= (WARN_TEMP - 5 if "temperatur" in warn.aktiv else WARN_TEMP),
            f"**{socket.gethostname()}** ist {grad:.0f} °C heiß.",
            f"**{socket.gethostname()}** ist wieder bei {grad:.0f} °C.",
        )
    ergebnisse = await asyncio.gather(*(dienst_laeuft(session, url) for _, url in DIENSTE))
    for (name, _), laeuft in zip(DIENSTE, ergebnisse):
        warn.melde(
            f"dienst:{name}", not laeuft, f"**{name}** antwortet nicht.", f"**{name}** läuft wieder."
        )

    try:
        s = await hole_status(session)
        speicher = await proxmox(session, "GET", "storage") if PVE_URL else []
    except Exception as fehler:
        hinweis(f"Serverabfrage fehlgeschlagen: {type(fehler).__name__}: {fehler}")
        s = None
    warn.melde(
        "server", s is None, f"**{SERVER_NAME}** antwortet nicht.", f"**{SERVER_NAME}** ist wieder da."
    )
    if s is None:
        return

    warn.melde_prozent(
        "ram", "Arbeitsspeicher", s.ram_belegt / s.ram_gesamt * 100, WARN_RAM, minuten=10
    )
    warn.melde_prozent(
        "platte", "Systemplatte", s.platte_belegt / s.platte_gesamt * 100, WARN_PLATTE
    )
    for sp in speicher:
        # "local" liegt auf der Systemplatte und ist damit schon geprüft
        if sp["storage"] == "local" or not sp.get("active") or not sp.get("total"):
            continue
        warn.melde_prozent(
            f"speicher:{sp['storage']}",
            f"Speicher {sp['storage']}",
            sp["used"] / sp["total"] * 100,
            WARN_PLATTE,
        )


# ---------- Morgenbericht: Backups und Festplatten ----------

# SMART-Werte, bei denen alles über 0 auf eine sterbende Platte hindeuten kann
SMART_WERTE = {
    5: "ausgetauschte Sektoren",
    197: "wartende Sektoren",
    198: "unlesbare Sektoren",
}


async def pruefe_backups(session: aiohttp.ClientSession, seit: float) -> tuple[list[str], list[str]]:
    """Gibt Textzeilen und Probleme zurück."""
    seit = max(seit, time.time() - 7 * 86400) if seit else time.time() - 86400
    # Zwei Tage früher suchen, falls ein Backup sehr lange gelaufen ist
    aufgaben = await proxmox(
        session, "GET", f"tasks?typefilter=vzdump&source=all&limit=200&since={int(seit - 2 * 86400)}"
    )
    zeilen, probleme = [], []
    for a in sorted(aufgaben, key=lambda a: a["starttime"]):
        ziel = f"Backup {a['id']}" if a.get("id") else "Backup"
        wann = f"<t:{int(a['starttime'])}:f>"
        if not a.get("endtime"):
            zeilen.append(f"⏳ {ziel} läuft noch, gestartet {wann}")
            continue
        if a["endtime"] <= seit:
            continue
        ergebnis = a.get("status", "unbekannt")
        if ergebnis == "OK":
            zeilen.append(f"✅ {ziel} vom {wann}")
        elif ergebnis.startswith("WARNINGS"):
            zeilen.append(f"⚠️ {ziel} vom {wann}: fertig, aber mit Warnungen")
            probleme.append(f"backup:{a['upid']}")
        else:
            zeilen.append(f"❌ {ziel} vom {wann}: {ergebnis[:150]}")
            probleme.append(f"backup:{a['upid']}")
    return zeilen or ["⚪ In diesem Zeitraum lief kein Backup."], probleme


async def pruefe_platten(session: aiohttp.ClientSession) -> tuple[list[str], list[str]]:
    zeilen, probleme = [], []
    for platte in await proxmox(session, "GET", "disks/list", sekunden=60):
        name = f"{platte.get('model') or 'Festplatte'} ({platte['devpath']})"
        zustand = str(platte.get("health") or "UNKNOWN").upper()
        befunde = []
        if zustand not in ("PASSED", "OK", "UNKNOWN"):
            befunde.append(f"SMART meldet {zustand}")
        rest = platte.get("wearout")  # bei SSDs: verbleibende Lebensdauer in Prozent
        if isinstance(rest, (int, float)) and rest <= 10:
            befunde.append(f"nur noch {rest:.0f} % Lebensdauer")
        if zustand != "UNKNOWN":
            try:
                smart = await proxmox(
                    session,
                    "GET",
                    f"disks/smart?disk={quote(platte['devpath'], safe='')}",
                    sekunden=60,
                )
            except (aiohttp.ClientError, asyncio.TimeoutError):
                smart = {}
            for wert in smart.get("attributes") or []:
                try:
                    nummer = int(wert["id"])
                    anzahl = int(str(wert["raw"]).split()[0])
                except (KeyError, ValueError, IndexError):
                    continue
                if nummer in SMART_WERTE and anzahl > 0:
                    befunde.append(f"{anzahl} {SMART_WERTE[nummer]}")
        if befunde:
            text = f"{name}: {', '.join(befunde)}"
            zeilen.append(f"⚠️ {text}")
            probleme.append(text)
        elif zustand == "UNKNOWN":
            zeilen.append(f"⚪ {name}: nicht prüfbar")
        else:
            zeilen.append(f"✅ {name}")
    return zeilen or ["⚪ Keine Festplatten gefunden."], probleme


async def pruefe_updates(session: aiohttp.ClientSession) -> tuple[list[str], list[str]]:
    try:
        pakete = await proxmox(session, "GET", "apt/update", sekunden=60)
    except aiohttp.ClientResponseError as fehler:
        if fehler.status != 403:
            raise
        return ["⚪ Proxmox erlaubt die Abfrage nicht, siehe ANLEITUNG.md."], []
    if not pakete:
        return ["✅ Alles aktuell."], []
    pakete.sort(key=lambda p: (p.get("Origin") != "Proxmox", p["Package"]))
    zeilen = [f"🔄 {len(pakete)} Updates verfügbar" if len(pakete) > 1 else "🔄 1 Update verfügbar"]
    zeilen += [
        f"{p['Package']}: {p.get('OldVersion') or 'neu'} → {p['Version']}" for p in pakete
    ]
    return zeilen, []


def kuerzen(zeilen: list[str], grenze: int) -> str:
    text = ""
    for i, zeile in enumerate(zeilen):
        if len(text) + len(zeile) > grenze - 40:
            return text + f"... und {len(zeilen) - i} weitere"
        text += zeile + "\n"
    return text


async def baue_bericht(
    session: aiohttp.ClientSession, seit: float
) -> tuple[discord.Embed, list[str]]:
    teile = await asyncio.gather(
        pruefe_backups(session, seit),
        pruefe_platten(session),
        pruefe_updates(session),
        return_exceptions=True,
    )
    anzeige = discord.Embed(title=f"📋 Bericht für {SERVER_NAME}")
    probleme: list[str] = []
    for name, teil in zip(("Backups", "Festplatten", "Updates"), teile):
        if isinstance(teil, BaseException):
            hinweis(f"Bericht, {name}: {type(teil).__name__}: {teil}")
            zeilen = ["❌ Konnte nicht abgefragt werden."]
            probleme.append(f"abfrage:{name}")
        else:
            zeilen, neue = teil
            probleme += neue
        anzeige.add_field(name=name, value=kuerzen(zeilen, 1024), inline=False)
    anzeige.color = discord.Color.orange() if probleme else discord.Color.green()
    anzeige.timestamp = discord.utils.utcnow()
    return anzeige, probleme


# ---------- Updates für den Raspberry Pi ----------

PI_ORDNER = Path("/var/lib/overwatch")
PI_SKRIPT = Path("/usr/local/sbin/overwatch-update")
PI_ZEILE = re.compile(r"^([^/\s]+)/(\S+) (\S+) \S+ \[upgradable from: ([^\]]+)\]$")


@dataclass
class Paket:
    name: str
    neu: str
    alt: str
    sicherheit: bool


async def pi_pakete() -> list[Paket]:
    """Verfügbare Updates laut der zuletzt geladenen Paketliste."""
    if not shutil.which("apt"):
        return []
    p = await asyncio.create_subprocess_exec(
        "apt", "list", "--upgradable",
        env={**os.environ, "LC_ALL": "C"},
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        ausgabe, _ = await asyncio.wait_for(p.communicate(), 60)
    except asyncio.TimeoutError:
        p.kill()
        await p.wait()
        return []
    treffer = map(PI_ZEILE.match, ausgabe.decode(errors="replace").splitlines())
    pakete = [Paket(t[1], t[3], t[4], "security" in t[2]) for t in treffer if t]
    return sorted(pakete, key=lambda p: (not p.sicherheit, p.name))


def anzahl_updates(pakete: list[Paket]) -> str:
    text = "1 Update" if len(pakete) == 1 else f"{len(pakete)} Updates"
    wichtig = sum(p.sicherheit for p in pakete)
    if wichtig:
        text += f", davon {wichtig} für die Sicherheit"
    return text


def pi_ergebnis() -> dict:
    """Was der letzte Lauf ergeben hat: zeit, aktion und ok."""
    try:
        daten = json.loads((PI_ORDNER / "ergebnis.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return daten if isinstance(daten, dict) else {}


def pi_neustart_noetig() -> bool:
    """Wahr, wenn ein neuerer Systemkern installiert ist als der, der gerade läuft."""
    if Path("/run/reboot-required").exists():
        return True
    if not hasattr(os, "uname"):
        return False

    def version(name: str) -> tuple[int, ...]:
        return tuple(int(z) for z in re.findall(r"\d+", name.split("+")[0]))

    laeuft = os.uname().release
    # nur Kerne derselben Sorte vergleichen, auf dem Pi sind mehrere installiert
    kern, plus, sorte = laeuft.partition("+")
    if not plus:
        return False
    try:
        kerne = [p.name for p in Path("/lib/modules").iterdir()]
    except OSError:
        return False
    return any(k.partition("+")[2] == sorte and version(k) > version(kern) for k in kerne)


# ---------- Verlauf ----------

AUFHEBEN = 8 * 86400  # Messwerte so viele Sekunden behalten
# Getrennt speichern, damit sich PC und Server nach dem Umzug nicht vermischen
QUELLE = f"{PVE_URL}/{PVE_NODE}" if PVE_URL else f"lokal/{socket.gethostname()}"


def verlauf_db() -> sqlite3.Connection:
    db = sqlite3.connect(VERLAUFDATEI)
    db.execute("CREATE TABLE IF NOT EXISTS werte (zeit REAL, quelle TEXT, cpu REAL, ram REAL)")
    db.execute("CREATE INDEX IF NOT EXISTS nach_zeit ON werte (zeit)")
    db.execute("CREATE TABLE IF NOT EXISTS temperatur (zeit REAL PRIMARY KEY, grad REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS ereignisse (zeit REAL, art TEXT, text TEXT)")
    db.execute(
        "CREATE TABLE IF NOT EXISTS verwarnungen "
        "(zeit REAL, server INTEGER, nutzer INTEGER, von TEXT, grund TEXT)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS fehler (zeit REAL, anzahl INTEGER, text TEXT PRIMARY KEY, spur TEXT)"
    )
    return db


def verlauf_speichern(s: Status) -> None:
    jetzt = time.time()
    with closing(verlauf_db()) as db, db:
        db.execute(
            "INSERT INTO werte VALUES (?, ?, ?, ?)",
            (jetzt, QUELLE, s.cpu, s.ram_belegt / s.ram_gesamt * 100),
        )
        db.execute("DELETE FROM werte WHERE zeit < ?", (jetzt - AUFHEBEN,))


def temperatur_speichern(grad: float) -> None:
    jetzt = time.time()
    with closing(verlauf_db()) as db, db:
        db.execute("INSERT OR REPLACE INTO temperatur VALUES (?, ?)", (jetzt, grad))
        db.execute("DELETE FROM temperatur WHERE zeit < ?", (jetzt - AUFHEBEN,))


def temperatur_lesen(sekunden: int) -> list[tuple[float, float]]:
    with closing(verlauf_db()) as db:
        return db.execute(
            "SELECT zeit, grad FROM temperatur WHERE zeit >= ? ORDER BY zeit",
            (time.time() - sekunden,),
        ).fetchall()


def protokoll(art: str, text: str) -> None:
    """Merkt sich ein Ereignis für die Weboberfläche. art: aktion, warnung, gut oder system."""
    jetzt = time.time()
    try:
        with closing(verlauf_db()) as db, db:
            db.execute(
                "INSERT INTO ereignisse VALUES (?, ?, ?)", (jetzt, art, text.replace("**", "")[:500])
            )
            db.execute("DELETE FROM ereignisse WHERE zeit < ?", (jetzt - 90 * 86400,))
    except sqlite3.Error as fehler:  # ein fehlender Eintrag darf nichts aufhalten
        print(f"Protokoll: {fehler}")


def hinweis(text: str, spur: str = "") -> None:
    """Gibt einen Fehler aus und merkt ihn sich für die Weboberfläche."""
    for geheim in (TOKEN, PVE_TOKEN):
        if geheim:
            text, spur = text.replace(geheim, "***"), spur.replace(geheim, "***")
    print(text if not spur else f"{text}\n{spur}")
    try:
        with closing(verlauf_db()) as db, db:
            # gleiche Fehler zählen statt wiederholen
            db.execute(
                "INSERT INTO fehler VALUES (?, 1, ?, ?) ON CONFLICT(text) DO UPDATE "
                "SET zeit = excluded.zeit, anzahl = anzahl + 1, spur = excluded.spur",
                (time.time(), text[:500], spur[-4000:]),
            )
            db.execute(
                "DELETE FROM fehler WHERE text NOT IN (SELECT text FROM fehler ORDER BY zeit DESC LIMIT 100)"
            )
    except sqlite3.Error as fehler:
        print(f"Fehlerliste: {fehler}")


def fehler_lesen() -> list[dict]:
    with closing(verlauf_db()) as db:
        zeilen = db.execute("SELECT zeit, anzahl, text, spur FROM fehler ORDER BY zeit DESC").fetchall()
    return [dict(zip(("zeit", "anzahl", "text", "spur"), z)) for z in zeilen]


def fehler_leeren() -> None:
    with closing(verlauf_db()) as db, db:
        db.execute("DELETE FROM fehler")


class FehlerSammler(logging.Handler):
    """Nimmt Warnungen von discord.py mit auf, zum Beispiel wenn Discord den Bot ausbremst."""

    def emit(self, eintrag: logging.LogRecord) -> None:
        spur = ""
        if eintrag.exc_info and eintrag.exc_info[1]:
            spur = "".join(traceback.format_exception(eintrag.exc_info[1]))
        # Wartezeiten weglassen, damit gleiche Meldungen zusammenfallen
        text = re.sub(r"\d+\.\d+", "…", eintrag.getMessage())
        hinweis(f"discord.py: {text}", spur)


async def befehl_gescheitert(interaction: discord.Interaction, wo: str, fehler: Exception) -> None:
    """Antwortet verständlich, statt Discord „Anwendung reagiert nicht“ zeigen zu lassen."""
    fehler = getattr(fehler, "original", fehler)
    hinweis(
        f"{wo}: {type(fehler).__name__}: {fehler}", "".join(traceback.format_exception(fehler))
    )
    text = "Da ist bei mir etwas schiefgegangen. Der Fehler steht in der Weboberfläche."
    if interaction.type is discord.InteractionType.autocomplete:
        return
    try:
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)
    except discord.HTTPException:
        pass


class Ansicht(discord.ui.View):
    """Knöpfe, die bei einem Fehler Bescheid geben."""

    async def on_error(self, interaction: discord.Interaction, error: Exception, item) -> None:
        await befehl_gescheitert(interaction, f"Knopf {getattr(item, 'label', '')}", error)


def protokoll_lesen(anzahl: int = 300) -> list[tuple[float, str, str]]:
    with closing(verlauf_db()) as db:
        return db.execute(
            "SELECT zeit, art, text FROM ereignisse ORDER BY zeit DESC LIMIT ?", (anzahl,)
        ).fetchall()


def verlauf_lesen(sekunden: int) -> list[tuple[float, float, float]]:
    with closing(verlauf_db()) as db:
        return db.execute(
            "SELECT zeit, cpu, ram FROM werte WHERE quelle = ? AND zeit >= ? ORDER BY zeit",
            (QUELLE, time.time() - sekunden),
        ).fetchall()


def zusammenfassen(
    werte: list[tuple[float, float]], schritt: int
) -> tuple[list[datetime], list[float]]:
    """Bildet Mittelwerte je Zeitabschnitt. Fehlende Abschnitte bleiben eine Lücke."""
    gruppen: dict[int, list[float]] = {}
    for zeit, wert in werte:
        gruppen.setdefault(int(zeit // schritt), []).append(wert)
    x, y = [], []
    for nummer in range(min(gruppen), max(gruppen) + 1):
        gruppe = gruppen.get(nummer)
        x.append(datetime.fromtimestamp((nummer + 0.5) * schritt))
        y.append(sum(gruppe) / len(gruppe) if gruppe else float("nan"))
    return x, y


def male_verlauf(daten: list[tuple[float, float, float]], tage: int) -> io.BytesIO:
    # Erst hier laden: so startet der Bot schneller
    from matplotlib.dates import AutoDateLocator, DateFormatter
    from matplotlib.figure import Figure

    FLAECHE, TEXT, LEISE, GITTER = "#1a1a19", "#ffffff", "#c3c2b7", "#383835"
    bild = Figure(figsize=(9, 5.6), dpi=130, facecolor=FLAECHE, layout="constrained")
    bild.get_layout_engine().set(hspace=0.08, h_pad=0.12, w_pad=0.12)
    felder = bild.subplots(2, 1, sharex=True)
    jetzt = time.time()
    # Gibt es noch nicht genug Daten, beginnt das Diagramm beim ersten Messwert
    start = max(jetzt - tage * 86400, min(daten[0][0], jetzt - 600))
    spanne = jetzt - start
    schritt = 60 if spanne < 3 * 3600 else 300 if spanne <= 86400 else 1800
    for feld, spalte, name, farbe in (
        (felder[0], 1, "Prozessor", "#3987e5"),
        (felder[1], 2, "Arbeitsspeicher", "#199e70"),
    ):
        werte = [(d[0], d[spalte]) for d in daten]
        x, y = zusammenfassen(werte, schritt)
        einzeln = [w for _, w in werte]
        feld.set_facecolor(FLAECHE)
        feld.fill_between(x, y, color=farbe, alpha=0.12, linewidth=0)
        feld.plot(
            x, y, color=farbe, linewidth=2, solid_capstyle="round",
            marker="o" if len(x) < 4 else None, markersize=6,
        )
        feld.set_title(name, loc="left", color=TEXT, fontsize=13, fontweight="bold")
        feld.set_title(
            f"Durchschnitt {sum(einzeln) / len(einzeln):.0f} %, höchster Wert {max(einzeln):.0f} %",
            loc="right", color=LEISE, fontsize=11,
        )
        feld.set_ylim(0, 100)
        feld.set_yticks([0, 50, 100], ["0 %", "50 %", "100 %"])
        feld.grid(axis="y", color=GITTER, linewidth=0.8)
        feld.set_axisbelow(True)
        feld.tick_params(colors=LEISE, labelsize=10, length=0)
        for rand in feld.spines.values():
            rand.set_visible(False)
    felder[1].set_xlim(datetime.fromtimestamp(start), datetime.fromtimestamp(jetzt))
    felder[1].xaxis.set_major_locator(AutoDateLocator(minticks=4, maxticks=9))
    felder[1].xaxis.set_major_formatter(DateFormatter("%H:%M" if spanne <= 86400 else "%d.%m." if spanne > 4 * 86400 else "%d.%m. %H:%M"))
    puffer = io.BytesIO()
    bild.savefig(puffer, format="png", facecolor=FLAECHE)
    puffer.seek(0)
    return puffer


# ---------- Bot ----------


# Nur diese Befehle gibt es auf jedem Discord-Server. Alles andere ist Homelab
# und bleibt auf dem Heimserver, auch künftige Befehle.
UEBERALL = {
    "leeren", "willkommen", "autorolle", "rollenauswahl", "umfrage", "langsam", "verwarnen",
    "verwarnungen", "timeout", "kick", "bann", "entbannen", "modlog", "serverinfo",
    "nutzerinfo", "hilfe",
}


class Befehlsbaum(app_commands.CommandTree):
    """Zweite Sperre, falls Discord einen Homelab-Befehl noch woanders anzeigt."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        name = (interaction.data or {}).get("name")
        heim = self.client.heim_id
        if name in UEBERALL or name in sound_einstellungen()["befehle"] or (heim is not None and interaction.guild_id == heim):
            return True
        if interaction.type is discord.InteractionType.application_command:
            await interaction.response.send_message(
                "Diesen Befehl gibt es auf diesem Discord-Server nicht.", ephemeral=True
            )
        return False

    async def on_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
        if isinstance(error, app_commands.CheckFailure):
            return  # interaction_check hat schon geantwortet
        name = (interaction.data or {}).get("name", "?")
        await befehl_gescheitert(interaction, f"/{name}", error)


class StatusBot(discord.Client):
    def __init__(self) -> None:
        super().__init__(intents=discord.Intents(guilds=True))
        self.tree = Befehlsbaum(self)
        self.heim_id: int | None = None
        self.heim_befehle: list = []
        self.server: dict[str, dict] = {}  # Server-ID -> Einstellungen
        self.sieht_beitritte = False
        self.live: dict[str, int] = {}  # Kanal-ID -> Nachrichten-ID
        self.wird_geleert: set[int] = set()  # Kanäle, die gerade geleert werden
        self.warn = Warnungen()
        self.besitzer_id: int | None = None  # nur diese Person darf neu starten
        self.gemeldet = False
        self.hintergrund: set[asyncio.Task] = set()
        self.neue_version: dict | None = None
        self.pi_stand = pi_ergebnis().get("zeit")
        self.web = None  # läuft nur, wenn ein Passwort festgelegt ist
        self.http_session: aiohttp.ClientSession | None = None

    async def setup_hook(self) -> None:
        self.http_session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=8)
        )
        if MERKDATEI.exists():
            try:
                self.live = json.loads(MERKDATEI.read_text(encoding="utf-8"))
            except ValueError:
                print("live.json ist beschädigt und wird neu angelegt.")
        app = await self.application_info()
        self.besitzer_id = app.team.owner_id if app.team else app.owner.id
        # Beitritte meldet Discord nur, wenn "Server Members Intent" im Developer Portal an
        # ist. Fordert der Bot das an, obwohl es aus ist, darf er sich nicht verbinden.
        self.sieht_beitritte = bool(
            app.flags.gateway_guild_members or app.flags.gateway_guild_members_limited
        )
        self._connection._intents.members = self.sieht_beitritte
        self.add_dynamic_items(RollenKnopf)
        try:
            self.server = json.loads(SERVERDATEI.read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
        except ValueError:
            print("server.json ist beschädigt. Begrüßung und Auto-Rolle bitte neu einstellen.")
        if PVE_URL:  # ohne Proxmox gibt es nichts neu zu starten
            for befehl in proxmox_befehle():
                self.tree.add_command(befehl)
        self.warn.laden()
        self.aufzeichnen.start()
        self.pi_updates_melden.start()
        self.version_melden.start()
        self.nachts_sichern.start()
        if WAECHTER_URL:
            self.lebenszeichen.start()
        self.web = await web.starten(sys.modules[__name__], WEB_PORT)
        try:
            self.heim_id = int(json.loads(HEIMDATEI.read_text(encoding="utf-8"))["id"])
        except (OSError, ValueError, KeyError, TypeError):
            pass  # wird in on_ready bestimmt
        self.heim_befehle = [b for b in self.tree.get_commands() if b.name not in UEBERALL]
        for befehl in self.heim_befehle:
            self.tree.remove_command(befehl.name)
        for name in sound_einstellungen()["befehle"]:
            self.tree.add_command(sound_befehl(name))
        self.aktualisieren.start()
        self.ueberwachen.start()

    async def close(self) -> None:
        self.aktualisieren.cancel()
        self.ueberwachen.cancel()
        self.aufzeichnen.cancel()
        self.pi_updates_melden.cancel()
        self.version_melden.cancel()
        self.nachts_sichern.cancel()
        self.lebenszeichen.cancel()
        if self.web:
            await self.web.cleanup()
        if self.http_session:
            await self.http_session.close()
        await super().close()

    def speichern(self) -> None:
        MERKDATEI.write_text(json.dumps(self.live), encoding="utf-8")

    async def on_ready(self) -> None:
        if not self.gemeldet:  # on_ready kommt nach jeder neuen Verbindung
            self.gemeldet = True
            protokoll("system", "Bot gestartet")
            if self.heim_id is None:
                vorschlag = self.heim_vermuten()
                if vorschlag:
                    self.heim_merken(vorschlag)
                else:
                    print("Heimserver bitte in der Weboberfläche unter Discord auswählen.")
            await self.befehle_anmelden()
            aufgabe = asyncio.create_task(update_bestaetigen())
            self.hintergrund.add(aufgabe)
            aufgabe.add_done_callback(self.hintergrund.discard)
        print(f"Bot ist online als {self.user}.")
        if not self.guilds:
            print(f"\nDer Bot ist noch auf keinem Discord-Server. Einladen:\n{self.einladung()}\n")

    def einladung(self) -> str:
        rechte = discord.Permissions(
            view_channel=True,
            send_messages=True,
            embed_links=True,
            attach_files=True,
            manage_messages=True,
            read_message_history=True,
            manage_roles=True,
            manage_channels=True,
            kick_members=True,
            ban_members=True,
            moderate_members=True,
            send_polls=True,
            send_voice_messages=True,
        )
        return discord.utils.oauth_url(
            self.application_id, permissions=rechte, scopes=("bot", "applications.commands")
        )

    async def on_guild_join(self, server: discord.Guild) -> None:
        protokoll("system", f"Bot ist jetzt auf dem Discord-Server {server.name}")
        if self.heim_id is None and len(self.guilds) == 1:
            await self.heim_setzen(server.id)
        elif server.id == self.heim_id:  # nach einem Rauswurf sind die Befehle dort weg
            await anmelden(discord.Object(server.id), erzwingen=True)

    # ----- Einstellungen je Server und Beitritte -----

    def server_setzen(self, server_id: int, **werte) -> None:
        """Speichert Einstellungen. None löscht einen Eintrag."""
        eintrag = self.server.setdefault(str(server_id), {})
        for name, wert in werte.items():
            if wert is None:
                eintrag.pop(name, None)
            else:
                eintrag[name] = wert
        neu = SERVERDATEI.with_name("server.json.neu")
        neu.write_text(json.dumps(self.server, ensure_ascii=False), encoding="utf-8")
        os.replace(neu, SERVERDATEI)

    async def on_member_join(self, mitglied: discord.Member) -> None:
        if mitglied.bot:
            return
        werte = self.server.get(str(mitglied.guild.id), {})
        rolle = mitglied.guild.get_role(werte.get("autorolle") or 0)
        if rolle and rolle_problem(rolle) is None:
            try:
                await mitglied.add_roles(rolle, reason="Auto-Rolle")
            except discord.HTTPException as fehler:
                hinweis(f"Auto-Rolle auf {mitglied.guild.name}: {fehler}")
        kanal = mitglied.guild.get_channel(werte.get("willkommen_kanal") or 0)
        if kanal:
            try:
                await kanal.send(**begruessung(mitglied, werte))
            except discord.HTTPException as fehler:
                hinweis(f"Begrüßung auf {mitglied.guild.name}: {fehler}")

    async def on_error(self, event: str, *args, **kwargs) -> None:
        fehler = sys.exc_info()[1]
        hinweis(f"{event}: {type(fehler).__name__}: {fehler}", traceback.format_exc())

    async def on_guild_remove(self, server: discord.Guild) -> None:
        protokoll("system", f"Bot ist nicht mehr auf dem Discord-Server {server.name}")

    # ----- Heimserver -----

    def heim_vermuten(self) -> int | None:
        """Der einzige Server oder der, auf dem Warnungen oder Live-Anzeige schon laufen."""
        if len(self.guilds) == 1:
            return self.guilds[0].id
        kanaele = [self.warn.kanal, *map(int, self.live)]
        server = {k.guild.id for k in map(self.get_channel, filter(None, kanaele)) if k}
        return server.pop() if len(server) == 1 else None

    def heim_merken(self, server_id: int) -> None:
        self.heim_id = server_id
        HEIMDATEI.write_text(json.dumps({"id": server_id}), encoding="utf-8")

    def ist_daheim(self, kanal_id: int) -> bool:
        """Ob Homelab-Daten in diesen Kanal dürfen."""
        kanal = self.get_channel(kanal_id)
        # Threads kennt der Bot nicht immer. Sie können nur vom Heimserver stammen,
        # weil es /live und /warnungen woanders nicht gibt.
        return self.heim_id is not None and (kanal is None or kanal.guild.id == self.heim_id)

    async def befehle_anmelden(self) -> None:
        if self.heim_id is not None:
            heim = discord.Object(self.heim_id)
            self.tree.clear_commands(guild=heim)
            for befehl in self.heim_befehle:
                self.tree.add_command(befehl, guild=heim)
            try:
                await anmelden(heim)
            except discord.HTTPException as fehler:
                hinweis(f"Befehle auf dem Heimserver nicht angemeldet: {fehler}")
        try:
            await anmelden()
        except discord.HTTPException as fehler:
            hinweis(f"Befehle nicht angemeldet: {fehler}")

    async def heim_setzen(self, server_id: int) -> None:
        alt = self.heim_id
        self.heim_merken(server_id)
        # Anzeigen und Warnungen vom bisherigen Server dort nicht weiterführen
        self.live = {k: n for k, n in self.live.items() if self.ist_daheim(int(k))}
        self.speichern()
        if self.warn.kanal and not self.ist_daheim(self.warn.kanal):
            warnungen_ausschalten("Heimserver gewechselt")
        if alt is not None and alt != server_id:
            self.tree.clear_commands(guild=discord.Object(alt))
            try:
                await anmelden(discord.Object(alt))
            except discord.HTTPException as fehler:
                hinweis(f"Alte Befehle nicht entfernt: {fehler}")
        await self.befehle_anmelden()

    @tasks.loop(minutes=1)
    async def aktualisieren(self) -> None:
        if not self.live:
            return
        anzeige = await baue_anzeige(self.http_session)
        for kanal_id, nachricht_id in list(self.live.items()):
            if not self.ist_daheim(int(kanal_id)):
                continue
            kanal = self.get_partial_messageable(int(kanal_id))
            try:
                await kanal.get_partial_message(nachricht_id).edit(embed=anzeige)
            except (discord.NotFound, discord.Forbidden):
                # Nachricht oder Kanal gelöscht: nicht weiter versuchen
                if self.live.get(kanal_id) == nachricht_id:
                    del self.live[kanal_id]
                    self.speichern()
            except (discord.HTTPException, aiohttp.ClientError, OSError) as fehler:
                hinweis(f"Live-Anzeige nicht aktualisiert: {fehler}")

    @tasks.loop(minutes=1)
    async def lebenszeichen(self) -> None:
        # Bleibt das aus, schlägt healthchecks.io von außen Alarm
        try:
            async with self.http_session.get(WAECHTER_URL) as antwort:
                antwort.raise_for_status()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as fehler:
            hinweis(f"Lebenszeichen nicht gesendet: {type(fehler).__name__}")

    @tasks.loop(minutes=1)
    async def aufzeichnen(self) -> None:
        grad = eigene_temperatur()
        if grad is not None:
            try:
                await asyncio.to_thread(temperatur_speichern, grad)
            except sqlite3.Error as fehler:
                hinweis(f"Temperatur nicht gespeichert: {fehler}")
        try:
            s = await hole_status(self.http_session)
            await asyncio.to_thread(verlauf_speichern, s)
        except Exception as fehler:  # ein fehlender Messwert ist eine Lücke im Diagramm
            hinweis(f"Kein Messwert: {type(fehler).__name__}: {fehler}")

    @tasks.loop(minutes=30)
    async def pi_updates_melden(self) -> None:
        try:
            jetzt = datetime.now()
            # nicht nachts, sondern ab der Uhrzeit des Morgenberichts
            if not self.warn.kanal or not self.ist_daheim(self.warn.kanal) or jetzt.hour < BERICHT_STUNDE:
                return
            pakete = await pi_pakete()
            sicherheit = sorted(f"{p.name} {p.neu}" for p in pakete if p.sicherheit)
            neu = [p for p in sicherheit if p not in self.warn.pi_sicherheit]
            woche_um = self.warn.pi_gemeldet < time.time() - 7 * 86400
            # Sicherheitsupdates sofort, alles andere höchstens einmal pro Woche
            if not pakete or not (neu or woche_um):
                return
            text = f"🔄 Für den Raspberry Pi gibt es {anzahl_updates(pakete)}."
            text += " Installieren kannst du sie in der Weboberfläche unter Einstellungen."
            await self.get_partial_messageable(self.warn.kanal).send(text)
            self.warn.pi_gemeldet = time.time()
            self.warn.pi_sicherheit = sicherheit
            self.warn.speichern()
        except Exception as fehler:  # beim nächsten Mal wieder versuchen
            hinweis(f"Pi-Updates: {type(fehler).__name__}: {fehler}")

    @tasks.loop(hours=6)
    async def version_melden(self) -> None:
        try:
            neu = await neue_version_suchen()
            if not neu or neu["version"] == self.warn.version_gemeldet:
                return
            if not self.warn.kanal or not self.ist_daheim(self.warn.kanal):
                return
            zeilen = "".join(f"\n- {n}" for n in neu["neu"])
            await self.get_partial_messageable(self.warn.kanal).send(
                f"🆕 Version {neu['version']} von mir ist da.{zeilen}\n"
                "Installieren kannst du sie in der Weboberfläche unter Einstellungen.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
            self.warn.version_gemeldet = neu["version"]
            self.warn.speichern()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            pass  # GitHub ist mal nicht erreichbar, beim nächsten Mal wieder
        except Exception as fehler:
            hinweis(f"Versionssuche: {type(fehler).__name__}: {fehler}")

    @tasks.loop(minutes=20)
    async def nachts_sichern(self) -> None:
        try:
            if datetime.now().hour >= 3 and sicherung.letzte_automatische() < time.time() - 20 * 3600:
                await asyncio.to_thread(sicherung.automatisch)
        except Exception as fehler:
            hinweis(f"Nächtliche Sicherung: {type(fehler).__name__}: {fehler}")

    def pi_ergebnis_protokollieren(self) -> None:
        ergebnis = pi_ergebnis()
        if ergebnis.get("zeit") == self.pi_stand:
            return
        self.pi_stand = ergebnis.get("zeit")
        if ergebnis.get("aktion") == "installieren":
            if ergebnis.get("ok"):
                protokoll("gut", "Pi-Updates installiert")
            else:
                protokoll("warnung", "Pi-Updates sind fehlgeschlagen")

    @tasks.loop(minutes=1)
    async def ueberwachen(self) -> None:
        try:
            self.pi_ergebnis_protokollieren()
            # läuft auch ohne Warnkanal, damit das Protokoll vollständig ist
            await pruefe_werte(self.http_session, self.warn)
            if not self.warn.kanal or not self.ist_daheim(self.warn.kanal):
                self.warn.offen.clear()
                return
            if PVE_URL and self.warn.bericht_faellig(datetime.now()):
                await self.morgenbericht()
            await self.warnungen_senden()
        except Exception as fehler:  # die Überwachung darf nie ganz stehen bleiben
            hinweis(f"Überwachung: {type(fehler).__name__}: {fehler}")

    async def morgenbericht(self) -> None:
        anzeige, befunde = await baue_bericht(self.http_session, self.warn.letzter_bericht)
        # Nur bei neuen Problemen anpingen, nicht jeden Tag wegen desselben
        neu = [b for b in befunde if b not in self.warn.befunde]
        await self.get_partial_messageable(self.warn.kanal).send(
            content=f"<@{self.besitzer_id}> Bitte ansehen:" if neu else None, embed=anzeige
        )
        self.warn.befunde = befunde
        self.warn.letzter_bericht = time.time()
        self.warn.speichern()

    async def warnungen_senden(self) -> None:
        if not self.warn.offen:
            return
        anzahl = len(self.warn.offen)
        text = "\n".join(self.warn.offen)[:1800]
        if any(zeile.startswith("⚠️") for zeile in self.warn.offen):
            text = f"<@{self.besitzer_id}>\n{text}"
        try:
            await self.get_partial_messageable(self.warn.kanal).send(text)
        except (discord.NotFound, discord.Forbidden):
            hinweis("Ich darf im Warnkanal nicht schreiben. Bitte /warnungen neu einstellen.")
            return
        # erst nach dem Senden streichen, damit bei Aussetzern nichts verloren geht
        del self.warn.offen[:anzahl]
        self.warn.speichern()

    @version_melden.before_loop
    @pi_updates_melden.before_loop
    @lebenszeichen.before_loop
    @ueberwachen.before_loop
    @aktualisieren.before_loop
    async def warten(self) -> None:
        await self.wait_until_ready()


bot = StatusBot()


@bot.tree.command(name="status", description="Zeigt Laufzeit und Auslastung des Servers")
@app_commands.guild_only()
async def status(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    await interaction.followup.send(embed=await baue_anzeige(bot.http_session))


@bot.tree.command(
    name="live", description="Status-Anzeige in diesem Kanal, jede Minute aktualisiert"
)
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def live(interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True)
    anzeige = await baue_anzeige(bot.http_session)
    try:
        nachricht = await interaction.channel.send(embed=anzeige)
    except discord.Forbidden:
        await interaction.followup.send("Ich darf in diesem Kanal nicht schreiben.")
        return
    bot.live[str(interaction.channel_id)] = nachricht.id
    bot.speichern()
    await interaction.followup.send(
        "Fertig. Zum Beenden einfach die Status-Nachricht löschen."
    )


@bot.tree.command(name="verlauf", description="Diagramm der Auslastung")
@app_commands.describe(zeitraum="Ohne Angabe: die letzten 24 Stunden")
@app_commands.choices(
    zeitraum=[
        app_commands.Choice(name="24 Stunden", value=1),
        app_commands.Choice(name="7 Tage", value=7),
    ]
)
@app_commands.guild_only()
async def verlauf(
    interaction: discord.Interaction, zeitraum: app_commands.Choice[int] | None = None
) -> None:
    await interaction.response.defer()
    tage = zeitraum.value if zeitraum else 1
    daten = await asyncio.to_thread(verlauf_lesen, tage * 86400)
    if len(daten) < 2:
        await interaction.followup.send(
            "Ich habe noch keine Messwerte. Versuch es in ein paar Minuten noch einmal."
        )
        return
    try:
        bild = await asyncio.to_thread(male_verlauf, daten, tage)
    except ImportError:
        await interaction.followup.send(
            "Mir fehlt matplotlib. Bitte die neue requirements.txt in den Ordner legen "
            "und start.bat neu starten."
        )
        return
    titel = "letzte 24 Stunden" if tage == 1 else "letzte 7 Tage"
    anzeige = discord.Embed(
        title=f"📈 {SERVER_NAME}, {titel}", color=discord.Color.blurple()
    )
    anzeige.set_image(url="attachment://verlauf.png")
    await interaction.followup.send(
        embed=anzeige, file=discord.File(bild, filename="verlauf.png")
    )


def warnungen_ausschalten(wer: str) -> None:
    bot.warn.kanal = None
    bot.warn.offen.clear()
    bot.warn.aktiv.clear()
    bot.warn.zaehler.clear()
    bot.warn.speichern()
    protokoll("aktion", f"Warnungen ausgeschaltet ({wer})")


async def warnungen_einschalten(kanal, wer: str) -> None:
    text = (
        f"🔔 Warnungen für **{SERVER_NAME}** kommen ab jetzt hierher: "
        f"Speicherplatz ab {WARN_PLATTE} %, Arbeitsspeicher ab {WARN_RAM} %"
    )
    if DIENSTE:
        text += ", Ausfall von " + ", ".join(name for name, _ in DIENSTE)
    if PVE_URL:
        text += f". Um {BERICHT_STUNDE} Uhr kommt der Bericht zu Backups, Festplatten und Updates"
    await kanal.send((text + ".")[:1900])
    if not bot.warn.kanal:
        bot.warn.letzter_bericht = time.time()  # erster Bericht erst am nächsten Morgen
        # schon bestehende Probleme im neuen Kanal noch einmal melden
        bot.warn.aktiv.clear()
        bot.warn.zaehler.clear()
    bot.warn.kanal = kanal.id
    bot.warn.speichern()
    protokoll("aktion", f"Warnungen eingeschaltet in #{kanal} ({wer})")


@bot.tree.command(name="warnungen", description="Warnungen in diesem Kanal ein- oder ausschalten")
@app_commands.describe(schalter="An: Warnungen kommen in diesen Kanal")
@app_commands.choices(
    schalter=[
        app_commands.Choice(name="an", value="an"),
        app_commands.Choice(name="aus", value="aus"),
    ]
)
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def warnungen(
    interaction: discord.Interaction, schalter: app_commands.Choice[str]
) -> None:
    await interaction.response.defer(ephemeral=True)
    if schalter.value == "aus":
        warnungen_ausschalten(interaction.user.name)
        await interaction.followup.send("Warnungen sind aus.")
        return
    try:
        await warnungen_einschalten(interaction.channel, interaction.user.name)
    except discord.Forbidden:
        await interaction.followup.send("Ich darf in diesem Kanal nicht schreiben.")
        return
    await interaction.followup.send("Eingeschaltet.")


# ---------- Kanal leeren ----------

# Diese Systemmeldungen lassen sich bei Discord nicht löschen
NICHT_LOESCHBAR = {
    discord.MessageType.channel_name_change,
    discord.MessageType.channel_icon_change,
    discord.MessageType.thread_starter_message,
}


class LeerenBestaetigen(Ansicht):
    def __init__(self, anzahl: int | None) -> None:
        super().__init__(timeout=60)
        self.anzahl = anzahl

    @discord.ui.button(label="Ja, löschen", style=discord.ButtonStyle.danger)
    async def ja(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        kanal = interaction.channel
        if kanal.id in bot.wird_geleert:
            await interaction.response.edit_message(
                content="Dieser Kanal wird gerade schon geleert.", view=None
            )
            return
        bot.wird_geleert.add(kanal.id)
        try:
            await interaction.response.edit_message(
                content="Ich lösche ... Das kann bei alten Nachrichten dauern.", view=None
            )
            live_id = bot.live.get(str(kanal.id))

            def darf_weg(nachricht: discord.Message) -> bool:
                return (
                    not nachricht.pinned
                    and nachricht.id != live_id
                    and nachricht.type not in NICHT_LOESCHBAR
                )

            try:
                # before: was ab jetzt geschrieben wird, bleibt stehen
                weg = await kanal.purge(
                    limit=self.anzahl,
                    check=darf_weg,
                    before=interaction.created_at,
                    reason=f"/leeren von {interaction.user}",
                )
                ergebnis = f"Fertig, {len(weg)} Nachrichten gelöscht."
                protokoll("aktion", f"#{kanal} geleert: {len(weg)} Nachrichten ({interaction.guild.name}, {interaction.user.name})")
            except discord.Forbidden:
                ergebnis = (
                    "Mir fehlen Rechte. Ich brauche hier „Nachrichten verwalten“ "
                    "und „Nachrichtenverlauf anzeigen“."
                )
            except discord.HTTPException as fehler:
                hinweis(f"Leeren abgebrochen: {fehler}")
                ergebnis = "Das Löschen wurde unterbrochen. Bitte noch einmal versuchen."
        finally:
            bot.wird_geleert.discard(kanal.id)
        try:
            await interaction.edit_original_response(content=ergebnis)
        except discord.HTTPException:
            print(ergebnis)  # nach 15 Minuten kann Discord die Antwort nicht mehr ändern

    @discord.ui.button(label="Abbrechen", style=discord.ButtonStyle.secondary)
    async def nein(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(
            content="Abgebrochen, nichts gelöscht.", view=None
        )


@bot.tree.command(name="leeren", description="Löscht Nachrichten in diesem Kanal")
@app_commands.describe(anzahl="Nur die letzten X Nachrichten (leer lassen = alle)")
@app_commands.guild_only()
@app_commands.default_permissions(manage_messages=True)
async def leeren(
    interaction: discord.Interaction,
    anzahl: app_commands.Range[int, 1, 10000] | None = None,
) -> None:
    if not interaction.permissions.manage_messages:
        await interaction.response.send_message(
            "Dafür brauchst du das Recht „Nachrichten verwalten“.", ephemeral=True
        )
        return
    rechte = interaction.app_permissions
    if not (rechte.manage_messages and rechte.read_message_history):
        await interaction.response.send_message(
            "Mir fehlen Rechte. Ich brauche hier „Nachrichten verwalten“ "
            "und „Nachrichtenverlauf anzeigen“.",
            ephemeral=True,
        )
        return
    was = f"die letzten {anzahl} Nachrichten" if anzahl else "**alle** Nachrichten"
    await interaction.response.send_message(
        f"Wirklich {was} in {interaction.channel.mention} löschen? "
        "Das lässt sich nicht rückgängig machen.\n"
        "Angepinnte Nachrichten und die Live-Anzeige bleiben stehen.",
        view=LeerenBestaetigen(anzahl),
        ephemeral=True,
    )


# ---------- Neustart über Proxmox ----------


@dataclass
class Gast:
    """Ein Container (lxc) oder eine virtuelle Maschine (qemu)."""

    art: str
    nummer: int
    name: str
    laeuft: bool
    laufzeit: float = 0
    cpu: float = 0  # Prozent
    ram_belegt: float = 0
    ram_gesamt: float = 0

    @property
    def pfad(self) -> str:
        return f"{self.art}/{self.nummer}"


async def hole_gaeste(session: aiohttp.ClientSession) -> list[Gast]:
    listen = await asyncio.gather(
        proxmox(session, "GET", "lxc"), proxmox(session, "GET", "qemu")
    )
    gaeste = [
        Gast(
            art=art,
            nummer=int(g["vmid"]),
            name=g.get("name") or str(g["vmid"]),
            laeuft=g["status"] == "running",
            laufzeit=g.get("uptime") or 0,
            cpu=(g.get("cpu") or 0) * 100,
            ram_belegt=g.get("mem") or 0,
            ram_gesamt=g.get("maxmem") or 0,
        )
        for art, liste in zip(("lxc", "qemu"), listen)
        for g in liste
        if not g.get("template")
    ]
    return sorted(gaeste, key=lambda g: g.nummer)


def erklaere_fehler(fehler: Exception) -> str:
    hinweis(f"Proxmox-Fehler: {type(fehler).__name__}: {fehler}")
    if isinstance(fehler, aiohttp.ClientResponseError) and fehler.status in (401, 403):
        return (
            "Proxmox lehnt das ab. Dem Zugang des Bots fehlt das Recht dafür, "
            "siehe ANLEITUNG.md."
        )
    return "Das hat nicht geklappt. Details stehen im Fenster des Bots."


async def warte_auf_aufgabe(
    session: aiohttp.ClientSession, aufgabe: str, hoechstens: int = 240, pause: int = 2
) -> str | None:
    """Wartet auf eine Proxmox-Aufgabe. Ergebnis 'OK', Fehlertext oder None (dauert noch)."""
    pfad = f"tasks/{quote(aufgabe, safe='')}/status"
    ende = time.monotonic() + hoechstens
    while time.monotonic() < ende:
        await asyncio.sleep(pause)
        try:
            stand = await proxmox(session, "GET", pfad)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            continue  # kurzer Aussetzer, gleich noch einmal
        if stand["status"] == "stopped":
            return stand.get("exitstatus", "unbekannt")
    return None


async def nur_besitzer(interaction: discord.Interaction) -> bool:
    if bot.besitzer_id is not None and interaction.user.id == bot.besitzer_id:
        return True
    await interaction.response.send_message(
        "Das darf nur der Besitzer des Bots.", ephemeral=True
    )
    return False


async def schalte(gast: Gast | None, aktion: str) -> str:
    """Führt neustart, start oder stop aus. gast=None ist der ganze Server."""
    if gast is None:
        await proxmox(bot.http_session, "POST", "status", command="reboot")
        return f"🔄 **{SERVER_NAME}** startet neu. Das dauert ein paar Minuten."
    # timeout: so lange darf das saubere Herunterfahren dauern
    befehl, daten = {
        "neustart": ("reboot", {"timeout": "180"}),
        "start": ("start", {}),
        "stop": ("shutdown", {"timeout": "180"}),
    }[aktion]
    aufgabe = await proxmox(bot.http_session, "POST", f"{gast.pfad}/status/{befehl}", **daten)
    ende = await warte_auf_aufgabe(bot.http_session, aufgabe)
    if ende is None:
        return f"⚠️ **{gast.name}** braucht ungewöhnlich lange. Schau in Proxmox nach."
    if ende == "OK" or ende.startswith("WARNINGS"):
        if aktion == "stop":
            return f"🔴 **{gast.name}** ist jetzt aus."
        return f"🟢 **{gast.name}** läuft."
    return f"❌ **{gast.name}**: Proxmox meldet einen Fehler: {ende[:300]}"


class Bestaetigen(Ansicht):
    """Rückfrage vor einer Aktion. gast=None steht für den ganzen Server."""

    def __init__(self, gast: Gast | None, aktion: str) -> None:
        super().__init__(timeout=60)
        self.gast = gast
        self.aktion = aktion  # neustart, start oder stop

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await nur_besitzer(interaction)

    @discord.ui.button(label="Ja, ausführen", style=discord.ButtonStyle.danger)
    async def ja(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        name = self.gast.name if self.gast else SERVER_NAME
        text = f"⏳ **{name}**: Befehl wird ausgeführt ..."
        if self.gast is None or ist_eigener_container(self.gast):
            text += "\nLaufe ich selbst darauf, bin ich gleich kurz offline."
        await interaction.response.edit_message(content=text, view=None)
        print(f"{self.aktion}: {name}, ausgelöst von {interaction.user}")
        was = {"neustart": "Neustart", "start": "Einschalten", "stop": "Ausschalten"}[self.aktion]
        protokoll("aktion", f"{was} von {name} (Discord, {interaction.user.name})")
        try:
            ergebnis = await schalte(self.gast, self.aktion)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as fehler:
            ergebnis = erklaere_fehler(fehler)
        try:
            await interaction.edit_original_response(content=ergebnis)
        except discord.HTTPException:
            print(ergebnis)

    @discord.ui.button(label="Abbrechen", style=discord.ButtonStyle.secondary)
    async def nein(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(content="Abgebrochen.", view=None)


def ist_eigener_container(gast: Gast) -> bool:
    return gast.name.lower() == socket.gethostname().lower()


async def finde_gast(interaction: discord.Interaction, eingabe: str) -> Gast | None:
    """Prüft den Besitzer und sucht den Container. Bei None ist schon geantwortet."""
    if not await nur_besitzer(interaction):
        return None
    await interaction.response.defer(ephemeral=True)
    try:
        gaeste = await hole_gaeste(bot.http_session)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as fehler:
        await interaction.followup.send(erklaere_fehler(fehler), ephemeral=True)
        return None
    # aus der Vorschlagsliste kommt "lxc/101", von Hand getippt geht auch Name oder Nummer
    gesucht = eingabe.strip().lower()
    treffer = [g for g in gaeste if gesucht in (g.pfad, str(g.nummer), g.name.lower())]
    if len(treffer) == 1:
        return treffer[0]
    await interaction.followup.send(
        "Den Container habe ich nicht eindeutig gefunden. Bitte aus der Liste auswählen.",
        ephemeral=True,
    )
    return None


async def container_vorschlaege(
    interaction: discord.Interaction, eingabe: str
) -> list[app_commands.Choice[str]]:
    if bot.besitzer_id is None or interaction.user.id != bot.besitzer_id:
        return []
    try:
        gaeste = await asyncio.wait_for(hole_gaeste(bot.http_session), 2.5)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return []
    return [
        app_commands.Choice(
            name=f"{'🟢' if g.laeuft else '🔴'} {g.name} ({g.nummer})"[:100], value=g.pfad
        )
        for g in gaeste
        if eingabe.lower() in f"{g.name} {g.nummer}".lower()
    ][:25]


@app_commands.command(
    name="container-neustart", description="Startet einen einzelnen Container oder eine VM neu"
)
@app_commands.describe(container="Welcher Container?")
@app_commands.autocomplete(container=container_vorschlaege)
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def container_neustart(interaction: discord.Interaction, container: str) -> None:
    gast = await finde_gast(interaction, container)
    if gast is None:
        return
    if gast.laeuft:
        frage = f"**{gast.name}** ({gast.nummer}) wirklich neu starten?"
        ansicht = Bestaetigen(gast, "neustart")
    else:
        frage = f"**{gast.name}** ({gast.nummer}) ist gerade aus. Starten?"
        ansicht = Bestaetigen(gast, "start")
    await interaction.followup.send(frage, view=ansicht, ephemeral=True)


@app_commands.command(name="container-start", description="Schaltet einen Container oder eine VM ein")
@app_commands.describe(container="Welcher Container?")
@app_commands.autocomplete(container=container_vorschlaege)
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def container_start(interaction: discord.Interaction, container: str) -> None:
    gast = await finde_gast(interaction, container)
    if gast is None:
        return
    if gast.laeuft:
        await interaction.followup.send(f"**{gast.name}** läuft schon.", ephemeral=True)
        return
    await interaction.followup.send(
        f"**{gast.name}** ({gast.nummer}) einschalten?",
        view=Bestaetigen(gast, "start"),
        ephemeral=True,
    )


@app_commands.command(name="container-stop", description="Fährt einen Container oder eine VM herunter")
@app_commands.describe(container="Welcher Container?")
@app_commands.autocomplete(container=container_vorschlaege)
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def container_stop(interaction: discord.Interaction, container: str) -> None:
    gast = await finde_gast(interaction, container)
    if gast is None:
        return
    if not gast.laeuft:
        await interaction.followup.send(f"**{gast.name}** ist schon aus.", ephemeral=True)
        return
    if ist_eigener_container(gast):
        await interaction.followup.send(
            "Das ist mein eigener Container. Danach könntest du mich über Discord "
            "nicht mehr einschalten, deshalb geht das nur in Proxmox.",
            ephemeral=True,
        )
        return
    await interaction.followup.send(
        f"**{gast.name}** ({gast.nummer}) wirklich herunterfahren?",
        view=Bestaetigen(gast, "stop"),
        ephemeral=True,
    )


@app_commands.command(name="server-neustart", description="Startet den ganzen Server neu")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def server_neustart(interaction: discord.Interaction) -> None:
    if not await nur_besitzer(interaction):
        return
    await interaction.response.send_message(
        f"Wirklich den **ganzen Server** {SERVER_NAME} neu starten? "
        "Alle Container und VMs gehen dabei kurz offline.",
        view=Bestaetigen(None, "neustart"),
        ephemeral=True,
    )


# ---------- Backup ----------


async def backup_ziel(session: aiohttp.ClientSession) -> dict | None:
    """Der eingestellte Speicher oder der mit dem meisten freien Platz."""
    speicher = [
        sp
        for sp in await proxmox(session, "GET", "storage?content=backup&enabled=1")
        if sp.get("active") and (not BACKUP_SPEICHER or sp["storage"] == BACKUP_SPEICHER)
    ]
    return max(speicher, key=lambda sp: sp.get("avail") or 0, default=None)


async def starte_backup(gast: Gast, speicher: str) -> str:
    return await proxmox(
        bot.http_session,
        "POST",
        "vzdump",
        vmid=str(gast.nummer),
        storage=speicher,
        mode="snapshot",
        compress="zstd",
        remove="0",  # alte Backups nie löschen
        **{"notes-template": "{{guestname}}, über Overwatch"},
    )


async def warte_auf_backup(gast: Gast, aufgabe: str) -> str:
    ende = await warte_auf_aufgabe(bot.http_session, aufgabe, 12 * 3600, 10)
    if ende is None:
        return f"⚠️ Das Backup von **{gast.name}** läuft seit 12 Stunden. Schau in Proxmox nach."
    if ende == "OK":
        return f"✅ Backup von **{gast.name}** ist fertig."
    if ende.startswith("WARNINGS"):
        return f"⚠️ Backup von **{gast.name}** ist fertig, aber mit Warnungen. Schau in Proxmox nach."
    return f"❌ Backup von **{gast.name}** ist fehlgeschlagen: {ende[:300]}"


class BackupBestaetigen(Ansicht):
    def __init__(self, gast: Gast, speicher: str) -> None:
        super().__init__(timeout=60)
        self.gast = gast
        self.speicher = speicher

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await nur_besitzer(interaction)

    @discord.ui.button(label="Backup starten", style=discord.ButtonStyle.primary)
    async def ja(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(
            content=f"⏳ Backup von **{self.gast.name}** läuft. Ich melde mich hier, wenn es fertig ist.",
            view=None,
        )
        try:
            aufgabe = await starte_backup(self.gast, self.speicher)
            protokoll("aktion", f"Backup von {self.gast.name} (Discord, {interaction.user.name})")
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as fehler:
            await interaction.edit_original_response(content=erklaere_fehler(fehler))
            return
        text = await warte_auf_backup(self.gast, aufgabe)
        # Als normale Nachricht, weil Discord Antworten nur 15 Minuten lang zulässt
        try:
            await interaction.channel.send(f"<@{interaction.user.id}> {text}")
        except discord.HTTPException:
            print(text)

    @discord.ui.button(label="Abbrechen", style=discord.ButtonStyle.secondary)
    async def nein(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(content="Abgebrochen.", view=None)


@app_commands.command(name="backup", description="Sichert einen Container oder eine VM sofort")
@app_commands.describe(container="Welcher Container?")
@app_commands.autocomplete(container=container_vorschlaege)
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def backup(interaction: discord.Interaction, container: str) -> None:
    gast = await finde_gast(interaction, container)
    if gast is None:
        return
    try:
        ziel = await backup_ziel(bot.http_session)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as fehler:
        await interaction.followup.send(erklaere_fehler(fehler), ephemeral=True)
        return
    if ziel is None:
        await interaction.followup.send(
            "Ich finde in Proxmox keinen Speicher für Backups, siehe ANLEITUNG.md.",
            ephemeral=True,
        )
        return
    frei = (ziel.get("avail") or 0) / 1024**3
    await interaction.followup.send(
        f"**{gast.name}** ({gast.nummer}) jetzt sichern?\n"
        f"Ziel: {ziel['storage']}, {frei:.0f} GB frei",
        view=BackupBestaetigen(gast, ziel["storage"]),
        ephemeral=True,
    )


# ---------- Für jeden Discord-Server: Begrüßung und Rollen ----------

WILLKOMMEN = "Willkommen auf {server}, {name}! 👋"
# Rollen mit solchen Rechten vergibt der Bot nie automatisch oder per Knopf
HEIKLE_RECHTE = discord.Permissions(
    administrator=True, manage_guild=True, manage_roles=True, manage_channels=True,
    manage_messages=True, manage_webhooks=True, manage_expressions=True, manage_threads=True,
    manage_nicknames=True, manage_events=True, kick_members=True, ban_members=True,
    moderate_members=True, mention_everyone=True, view_audit_log=True, move_members=True,
    mute_members=True, deafen_members=True,
)


def rolle_problem(rolle: discord.Role) -> str | None:
    """Warum der Bot diese Rolle nicht vergeben kann oder darf. None = in Ordnung."""
    if rolle.is_default() or rolle.managed:
        return f"{rolle.name} kann man nicht vergeben, sie gehört zu Discord oder einem Bot."
    if rolle.permissions.value & HEIKLE_RECHTE.value:
        return f"{rolle.name} hat Moderationsrechte. Solche Rollen vergebe ich nicht automatisch."
    ich = rolle.guild.me
    if not ich.guild_permissions.manage_roles:
        return "Mir fehlt das Recht „Rollen verwalten“."
    if rolle >= ich.top_role:
        return (
            f"{rolle.name} steht über meiner Rolle. Zieh meine Rolle in den "
            "Servereinstellungen unter „Rollen“ weiter nach oben."
        )
    return None


def darf_rolle_vergeben(nutzer: discord.Member, rolle: discord.Role) -> bool:
    return nutzer.id == nutzer.guild.owner_id or rolle < nutzer.top_role


def begruessung(mitglied: discord.Member, werte: dict) -> dict:
    text = werte.get("willkommen_text") or WILLKOMMEN
    for platzhalter, wert in (
        ("{server}", mitglied.guild.name),
        ("{anzahl}", str(mitglied.guild.member_count or "?")),
        ("{name}", mitglied.mention),
    ):
        text = text.replace(platzhalter, wert)
    # Nur das neue Mitglied anpingen, egal was im Text oder im Servernamen steht
    nur_neu = discord.AllowedMentions(everyone=False, roles=False, users=[mitglied])
    return {"content": text[:2000], "allowed_mentions": nur_neu}


async def nur_ich_sehe(interaction: discord.Interaction, text: str, **mehr) -> None:
    await interaction.response.send_message(text, ephemeral=True, **mehr)


async def hat_recht(interaction: discord.Interaction, recht: str, name: str) -> bool:
    """Prüft das Recht noch einmal selbst, falls es in den Servereinstellungen verstellt ist."""
    if getattr(interaction.permissions, recht):
        return True
    await nur_ich_sehe(interaction, f"Dafür brauchst du das Recht „{name}“.")
    return False


willkommen = app_commands.Group(
    name="willkommen",
    description="Begrüßung für neue Mitglieder",
    guild_only=True,
    default_permissions=discord.Permissions(manage_guild=True),
)
bot.tree.add_command(willkommen)


@willkommen.command(name="an", description="Schaltet die Begrüßung ein")
@app_commands.describe(
    kanal="Wohin die Begrüßung kommt",
    text="Eigener Text. Platzhalter: {name}, {server}, {anzahl}",
)
async def willkommen_an(
    interaction: discord.Interaction,
    kanal: discord.TextChannel,
    text: app_commands.Range[str, 1, 1000] | None = None,
) -> None:
    if not await hat_recht(interaction, "manage_guild", "Server verwalten"):
        return
    rechte = kanal.permissions_for(interaction.guild.me)
    if not (rechte.view_channel and rechte.send_messages):
        await nur_ich_sehe(interaction, f"In {kanal.mention} darf ich nicht schreiben.")
        return
    bot.server_setzen(interaction.guild_id, willkommen_kanal=kanal.id, willkommen_text=text)
    vorschau = begruessung(interaction.user, bot.server[str(interaction.guild_id)])["content"]
    antwort = f"Eingeschaltet in {kanal.mention}. So sieht es aus:\n{vorschau}"
    if not bot.sieht_beitritte:
        antwort += "\n\n" + INTENT_HINWEIS
    await nur_ich_sehe(interaction, antwort[:2000])


INTENT_HINWEIS = (
    "⚠️ Noch meldet mir Discord keine neuen Mitglieder. Der Besitzer des Bots muss im "
    "Developer Portal unter „Bot“ den „Server Members Intent“ einschalten und den Bot neu starten."
)


@willkommen.command(name="aus", description="Schaltet die Begrüßung aus")
async def willkommen_aus(interaction: discord.Interaction) -> None:
    if await hat_recht(interaction, "manage_guild", "Server verwalten"):
        bot.server_setzen(interaction.guild_id, willkommen_kanal=None, willkommen_text=None)
        await nur_ich_sehe(interaction, "Die Begrüßung ist aus.")


@bot.tree.command(name="autorolle", description="Diese Rolle bekommen neue Mitglieder automatisch")
@app_commands.describe(rolle="Leer lassen = ausschalten")
@app_commands.guild_only()
@app_commands.default_permissions(manage_roles=True)
async def autorolle(interaction: discord.Interaction, rolle: discord.Role | None = None) -> None:
    if not await hat_recht(interaction, "manage_roles", "Rollen verwalten"):
        return
    if rolle is None:
        bot.server_setzen(interaction.guild_id, autorolle=None)
        await nur_ich_sehe(interaction, "Die Auto-Rolle ist aus.")
        return
    problem = rolle_problem(rolle)
    if not problem and not darf_rolle_vergeben(interaction.user, rolle):
        problem = "Diese Rolle steht über deiner eigenen."
    if problem:
        await nur_ich_sehe(interaction, problem)
        return
    bot.server_setzen(interaction.guild_id, autorolle=rolle.id)
    antwort = f"Neue Mitglieder bekommen ab jetzt {rolle.mention}."
    if not bot.sieht_beitritte:
        antwort += "\n\n" + INTENT_HINWEIS
    await nur_ich_sehe(interaction, antwort)


class RollenKnopf(discord.ui.DynamicItem[discord.ui.Button], template=r"rolle:(?P<id>[0-9]+)"):
    """Knopf, der eine Rolle gibt oder wieder nimmt. Funktioniert auch nach einem Neustart."""

    def __init__(self, rolle_id: int, name: str = "Rolle") -> None:
        super().__init__(
            discord.ui.Button(
                label=name[:80], custom_id=f"rolle:{rolle_id}", style=discord.ButtonStyle.secondary
            )
        )
        self.rolle_id = rolle_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["id"]), item.label or "Rolle")

    async def callback(self, interaction: discord.Interaction) -> None:
        try:
            await self.umschalten(interaction)
        except Exception as fehler:
            await befehl_gescheitert(interaction, "Rollenknopf", fehler)

    async def umschalten(self, interaction: discord.Interaction) -> None:
        rolle = interaction.guild and interaction.guild.get_role(self.rolle_id)
        if not rolle:
            await nur_ich_sehe(interaction, "Diese Rolle gibt es nicht mehr.")
            return
        # noch einmal prüfen, die Rolle kann inzwischen mehr Rechte haben
        problem = rolle_problem(rolle)
        if problem:
            await nur_ich_sehe(interaction, problem)
            return
        try:
            if rolle in interaction.user.roles:
                await interaction.user.remove_roles(rolle, reason="Rollenauswahl")
                await nur_ich_sehe(interaction, f"{rolle.mention} ist weg.")
            else:
                await interaction.user.add_roles(rolle, reason="Rollenauswahl")
                await nur_ich_sehe(interaction, f"Du hast jetzt {rolle.mention}.")
        except discord.HTTPException as fehler:
            hinweis(f"Rollenauswahl: {fehler}")
            if not interaction.response.is_done():
                await nur_ich_sehe(interaction, "Discord hat das abgelehnt.")


@bot.tree.command(name="rollenauswahl", description="Nachricht mit Knöpfen, über die man sich Rollen holt")
@app_commands.describe(text="Was über den Knöpfen steht")
@app_commands.guild_only()
@app_commands.default_permissions(manage_roles=True)
async def rollenauswahl(
    interaction: discord.Interaction,
    text: app_commands.Range[str, 1, 1500],
    rolle1: discord.Role,
    rolle2: discord.Role | None = None,
    rolle3: discord.Role | None = None,
    rolle4: discord.Role | None = None,
    rolle5: discord.Role | None = None,
) -> None:
    if not await hat_recht(interaction, "manage_roles", "Rollen verwalten"):
        return
    rollen = list(dict.fromkeys(x for x in (rolle1, rolle2, rolle3, rolle4, rolle5) if x))
    for rolle in rollen:
        problem = rolle_problem(rolle)
        if not problem and not darf_rolle_vergeben(interaction.user, rolle):
            problem = f"{rolle.name} steht über deiner eigenen Rolle."
        if problem:
            await nur_ich_sehe(interaction, problem)
            return
    ansicht = discord.ui.View(timeout=None)
    for rolle in rollen:
        ansicht.add_item(RollenKnopf(rolle.id, rolle.name))
    try:
        await interaction.channel.send(
            text.replace("\\n", "\n"), view=ansicht, allowed_mentions=discord.AllowedMentions.none()
        )
    except discord.HTTPException:
        await nur_ich_sehe(interaction, "Ich darf in diesem Kanal nicht schreiben.")
        return
    await nur_ich_sehe(interaction, "Fertig. Zum Entfernen einfach die Nachricht löschen.")


# ---------- Für jeden Discord-Server: Moderation ----------


def mod_problem(interaction: discord.Interaction, ziel: discord.Member, recht: str) -> str | None:
    """Prüft die Rangfolge, damit niemand über den Bot mehr darf als selbst."""
    server, ich = interaction.guild, interaction.guild.me
    if ziel.id == interaction.user.id:
        return "Das geht nicht bei dir selbst."
    if ziel.id == ich.id:
        return "Das geht nicht bei mir."
    if ziel.id == server.owner_id:
        return "Das geht nicht beim Besitzer des Servers."
    if interaction.user.id != server.owner_id and ziel.top_role >= interaction.user.top_role:
        return "Dieses Mitglied hat eine gleich hohe oder höhere Rolle als du."
    if recht and not getattr(ich.guild_permissions, recht):
        return "Mir fehlt das Recht dafür. Lade mich mit dem aktuellen Link noch einmal ein."
    if recht and ziel.top_role >= ich.top_role:
        return "Dieses Mitglied hat eine gleich hohe oder höhere Rolle als ich."
    return None


async def mod_melden(interaction: discord.Interaction, text: str, grund: str | None) -> None:
    kanal_id = bot.server.get(str(interaction.guild_id), {}).get("modlog")
    kanal = interaction.guild.get_channel(kanal_id or 0)
    if not kanal:
        return
    anzeige = discord.Embed(description=text, color=discord.Color.orange())
    anzeige.add_field(name="Grund", value=(grund or "keiner angegeben")[:1024], inline=False)
    anzeige.add_field(name="Von", value=interaction.user.mention, inline=False)
    anzeige.timestamp = discord.utils.utcnow()
    try:
        await kanal.send(embed=anzeige)
    except discord.HTTPException as fehler:
        hinweis(f"Mod-Protokoll auf {interaction.guild.name}: {fehler}")


def audit(interaction: discord.Interaction, grund: str | None) -> str:
    return f"{interaction.user}: {grund or 'kein Grund angegeben'}"[:512]


class ModBestaetigen(Ansicht):
    """Rückfrage vor Kick und Bann."""

    def __init__(self, ziel: discord.Member, aktion: str, grund: str | None) -> None:
        super().__init__(timeout=60)
        self.ziel, self.aktion, self.grund = ziel, aktion, grund

    @discord.ui.button(label="Ja, ausführen", style=discord.ButtonStyle.danger)
    async def ja(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        recht = "ban_members" if self.aktion == "bann" else "kick_members"
        problem = mod_problem(interaction, self.ziel, recht)
        if problem or not getattr(interaction.permissions, recht):
            await interaction.response.edit_message(
                content=problem or "Dir fehlt inzwischen das Recht dafür.", view=None
            )
            return
        try:
            if self.aktion == "bann":
                await interaction.guild.ban(
                    self.ziel, reason=audit(interaction, self.grund), delete_message_seconds=0
                )
            else:
                await interaction.guild.kick(self.ziel, reason=audit(interaction, self.grund))
        except discord.HTTPException as fehler:
            hinweis(f"{self.aktion}: {fehler}")
            await interaction.response.edit_message(content="Discord hat das abgelehnt.", view=None)
            return
        was = "gebannt" if self.aktion == "bann" else "gekickt"
        await interaction.response.edit_message(content=f"{self.ziel} wurde {was}.", view=None)
        await mod_melden(interaction, f"{self.ziel.mention} ({self.ziel}) wurde {was}", self.grund)

    @discord.ui.button(label="Abbrechen", style=discord.ButtonStyle.secondary)
    async def nein(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(content="Abgebrochen.", view=None)


@bot.tree.command(name="kick", description="Wirft ein Mitglied vom Server")
@app_commands.guild_only()
@app_commands.default_permissions(kick_members=True)
async def kick(
    interaction: discord.Interaction,
    mitglied: discord.Member,
    grund: app_commands.Range[str, 1, 300] | None = None,
) -> None:
    if not await hat_recht(interaction, "kick_members", "Mitglieder kicken"):
        return
    problem = mod_problem(interaction, mitglied, "kick_members")
    if problem:
        await nur_ich_sehe(interaction, problem)
        return
    await nur_ich_sehe(
        interaction,
        f"{mitglied.mention} wirklich kicken? Mit einer Einladung kann die Person zurückkommen.",
        view=ModBestaetigen(mitglied, "kick", grund),
    )


@bot.tree.command(name="bann", description="Bannt ein Mitglied")
@app_commands.guild_only()
@app_commands.default_permissions(ban_members=True)
async def bann(
    interaction: discord.Interaction,
    mitglied: discord.Member,
    grund: app_commands.Range[str, 1, 300] | None = None,
) -> None:
    if not await hat_recht(interaction, "ban_members", "Mitglieder bannen"):
        return
    problem = mod_problem(interaction, mitglied, "ban_members")
    if problem:
        await nur_ich_sehe(interaction, problem)
        return
    await nur_ich_sehe(
        interaction,
        f"{mitglied.mention} wirklich bannen? Die Person kann nicht zurückkommen, bis du sie "
        "mit /entbannen freigibst. Ihre Nachrichten bleiben stehen.",
        view=ModBestaetigen(mitglied, "bann", grund),
    )


@bot.tree.command(name="entbannen", description="Hebt einen Bann auf")
@app_commands.describe(nutzer="Aus der Liste auswählen oder die Nutzer-ID eingeben")
@app_commands.guild_only()
@app_commands.default_permissions(ban_members=True)
async def entbannen(interaction: discord.Interaction, nutzer: str) -> None:
    if not await hat_recht(interaction, "ban_members", "Mitglieder bannen"):
        return
    if not (nutzer.isascii() and nutzer.isdigit() and len(nutzer) <= 20):
        await nur_ich_sehe(interaction, "Bitte jemanden aus der Liste auswählen.")
        return
    try:
        await interaction.guild.unban(discord.Object(int(nutzer)), reason=audit(interaction, None))
    except discord.NotFound:
        await nur_ich_sehe(interaction, "Diese Person ist nicht gebannt.")
        return
    except discord.HTTPException:
        await nur_ich_sehe(interaction, "Mir fehlt das Recht dafür.")
        return
    await nur_ich_sehe(interaction, "Der Bann ist aufgehoben.")
    await mod_melden(interaction, f"Bann von <@{nutzer}> aufgehoben", None)


@entbannen.autocomplete("nutzer")
async def gebannte(interaction: discord.Interaction, eingabe: str) -> list[app_commands.Choice[str]]:
    if not interaction.permissions.ban_members:
        return []
    treffer = []
    try:
        async with asyncio.timeout(2.5):
            async for eintrag in interaction.guild.bans(limit=200):
                if eingabe.lower() in f"{eintrag.user} {eintrag.user.id}".lower():
                    treffer.append(
                        app_commands.Choice(name=str(eintrag.user)[:100], value=str(eintrag.user.id))
                    )
    except (discord.HTTPException, TimeoutError):
        pass
    return treffer[:25]


@bot.tree.command(name="timeout", description="Schaltet ein Mitglied für eine Weile stumm")
@app_commands.choices(
    dauer=[
        app_commands.Choice(name=n, value=m)
        for n, m in (
            ("5 Minuten", 5), ("10 Minuten", 10), ("1 Stunde", 60), ("6 Stunden", 360),
            ("1 Tag", 1440), ("1 Woche", 10080), ("Aufheben", 0),
        )
    ]
)
@app_commands.guild_only()
@app_commands.default_permissions(moderate_members=True)
async def timeout(
    interaction: discord.Interaction,
    mitglied: discord.Member,
    dauer: app_commands.Choice[int],
    grund: app_commands.Range[str, 1, 300] | None = None,
) -> None:
    if not await hat_recht(interaction, "moderate_members", "Mitglieder im Timeout"):
        return
    problem = mod_problem(interaction, mitglied, "moderate_members")
    if not problem and dauer.value and mitglied.guild_permissions.administrator:
        problem = "Admins kann Discord nicht stummschalten."
    if problem:
        await nur_ich_sehe(interaction, problem)
        return
    bis = timedelta(minutes=dauer.value) if dauer.value else None
    try:
        await mitglied.timeout(bis, reason=audit(interaction, grund))
    except discord.HTTPException:
        await nur_ich_sehe(interaction, "Discord hat das abgelehnt.")
        return
    text = f"hat Timeout: {dauer.name}" if dauer.value else "hat keinen Timeout mehr"
    await nur_ich_sehe(interaction, f"{mitglied.mention} {text}.")
    await mod_melden(interaction, f"{mitglied.mention} {text}", grund)


def verwarnung_eintragen(server: int, nutzer: int, von: str, grund: str) -> int:
    with closing(verlauf_db()) as db, db:
        db.execute(
            "INSERT INTO verwarnungen VALUES (?, ?, ?, ?, ?)", (time.time(), server, nutzer, von, grund)
        )
        return db.execute(
            "SELECT COUNT(*) FROM verwarnungen WHERE server = ? AND nutzer = ?", (server, nutzer)
        ).fetchone()[0]


@bot.tree.command(name="verwarnen", description="Verwarnt ein Mitglied und merkt es sich")
@app_commands.guild_only()
@app_commands.default_permissions(moderate_members=True)
async def verwarnen(
    interaction: discord.Interaction,
    mitglied: discord.Member,
    grund: app_commands.Range[str, 1, 300],
) -> None:
    if not await hat_recht(interaction, "moderate_members", "Mitglieder im Timeout"):
        return
    problem = mod_problem(interaction, mitglied, "") or (
        "Bots kann man nicht verwarnen." if mitglied.bot else None
    )
    if problem:
        await nur_ich_sehe(interaction, problem)
        return
    await interaction.response.defer(ephemeral=True)
    anzahl = await asyncio.to_thread(
        verwarnung_eintragen, interaction.guild_id, mitglied.id, str(interaction.user), grund
    )
    text = f"{mitglied.mention} ist verwarnt, das ist die {anzahl}. Verwarnung."
    try:
        await mitglied.send(f"Du wurdest auf **{interaction.guild.name}** verwarnt: {grund}")
    except discord.HTTPException:
        text += " Eine private Nachricht ging nicht, die Person lässt keine zu."
    await interaction.followup.send(text, ephemeral=True)
    await mod_melden(interaction, f"{mitglied.mention} wurde verwarnt ({anzahl}. Verwarnung)", grund)


@bot.tree.command(name="verwarnungen", description="Zeigt oder löscht die Verwarnungen eines Mitglieds")
@app_commands.describe(loeschen="Alle Verwarnungen dieses Mitglieds löschen")
@app_commands.guild_only()
@app_commands.default_permissions(moderate_members=True)
async def verwarnungen(
    interaction: discord.Interaction, mitglied: discord.User, loeschen: bool = False
) -> None:
    if not await hat_recht(interaction, "moderate_members", "Mitglieder im Timeout"):
        return
    wer = (interaction.guild_id, mitglied.id)
    if loeschen:
        if mitglied.id == interaction.user.id and mitglied.id != interaction.guild.owner_id:
            await nur_ich_sehe(interaction, "Die eigenen Verwarnungen kannst du nicht löschen.")
            return
        with closing(verlauf_db()) as db, db:
            anzahl = db.execute(
                "DELETE FROM verwarnungen WHERE server = ? AND nutzer = ?", wer
            ).rowcount
        await nur_ich_sehe(interaction, f"{anzahl} Verwarnungen von {mitglied.mention} gelöscht.")
        if anzahl:
            await mod_melden(interaction, f"Verwarnungen von {mitglied.mention} gelöscht", None)
        return
    with closing(verlauf_db()) as db:
        liste = db.execute(
            "SELECT zeit, von, grund FROM verwarnungen WHERE server = ? AND nutzer = ? "
            "ORDER BY zeit DESC", wer
        ).fetchall()
    zeilen = [f"<t:{int(zeit)}:d> von {von}: {grund}" for zeit, von, grund in liste]
    anzeige = discord.Embed(
        title=f"Verwarnungen von {mitglied}"[:256],
        description=kuerzen(zeilen, 4000) or "Keine.",
        color=discord.Color.orange() if zeilen else discord.Color.green(),
    )
    await interaction.response.send_message(embed=anzeige, ephemeral=True)


@bot.tree.command(name="modlog", description="Kanal, in dem Kicks, Banns und Verwarnungen protokolliert werden")
@app_commands.describe(kanal="Leer lassen = ausschalten")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def modlog(
    interaction: discord.Interaction, kanal: discord.TextChannel | None = None
) -> None:
    if not await hat_recht(interaction, "manage_guild", "Server verwalten"):
        return
    if kanal:
        rechte = kanal.permissions_for(interaction.guild.me)
        if not (rechte.view_channel and rechte.send_messages and rechte.embed_links):
            await nur_ich_sehe(interaction, f"In {kanal.mention} darf ich nicht schreiben.")
            return
    bot.server_setzen(interaction.guild_id, modlog=kanal.id if kanal else None)
    await nur_ich_sehe(
        interaction,
        f"Moderation wird in {kanal.mention} protokolliert. Der Kanal sollte nur für das Team "
        "sichtbar sein." if kanal else "Das Mod-Protokoll ist aus.",
    )


# ---------- Befehle bei Discord anmelden ----------


async def anmelden(ort: discord.Object | None = None, erzwingen: bool = False) -> bool:
    """Meldet Befehle an, aber nur wenn sich etwas geändert hat.

    Discord begrenzt das Anmelden. Wer es bei jedem Start tut, wird irgendwann ausgebremst.
    """
    wo = str(ort.id) if ort else "alle"
    befehle = [b.to_dict(bot.tree) for b in bot.tree.get_commands(guild=ort)]
    stand = hashlib.sha256(
        json.dumps([bot.application_id, befehle], sort_keys=True, default=str).encode()
    ).hexdigest()
    try:
        bekannt = json.loads(BEFEHLSDATEI.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        bekannt = {}
    if bekannt.get(wo) == stand and not erzwingen:
        return False
    await bot.tree.sync(guild=ort)
    bekannt[wo] = stand
    BEFEHLSDATEI.write_text(json.dumps(bekannt), encoding="utf-8")
    return True


async def anmelden_mit_frist(sekunden: int = 15) -> bool:
    """Falsch, wenn Discord gerade bremst. Das Anmelden läuft dann im Hintergrund weiter."""
    aufgabe = asyncio.create_task(anmelden())
    try:
        await asyncio.wait_for(asyncio.shield(aufgabe), sekunden)
        return True
    except asyncio.TimeoutError:
        bot.hintergrund.add(aufgabe)

        def fertig(t: asyncio.Task) -> None:
            bot.hintergrund.discard(t)
            if not t.cancelled() and t.exception():
                hinweis(f"Befehle verspätet nicht angemeldet: {t.exception()}")

        aufgabe.add_done_callback(fertig)
        return False


# ---------- Für jeden Discord-Server: Sounds als Sprachnachricht ----------

SOUND_SEKUNDEN = 60  # längere Dateien werden abgeschnitten
SOUND_ANZAHL = 50
SOUND_BEFEHLE_HOECHSTENS = 20
SOUND_STANDARD = {"befehle": ["aidaa", "uganda"], "pause": 15}


def sound_einstellungen() -> dict:
    """befehle: Namen der Soundbefehle, pause: Sekunden Wartezeit pro Person."""
    try:
        daten = json.loads((SOUNDORDNER / "einstellungen.json").read_text(encoding="utf-8"))
        return {"befehle": list(daten["befehle"]), "pause": int(daten["pause"])}
    except (OSError, ValueError, KeyError, TypeError):
        return {"befehle": list(SOUND_STANDARD["befehle"]), "pause": SOUND_STANDARD["pause"]}


def sound_einstellungen_schreiben(**werte) -> None:
    SOUNDORDNER.mkdir(exist_ok=True)
    neu = SOUNDORDNER / "einstellungen.neu"
    neu.write_text(json.dumps({**sound_einstellungen(), **werte}, ensure_ascii=False), encoding="utf-8")
    os.replace(neu, SOUNDORDNER / "einstellungen.json")


async def soundbefehl_anlegen(eingabe: str) -> tuple[str, bool]:
    """Gibt den Namen zurück und ob Discord den Befehl schon bestätigt hat."""
    name = eingabe.strip().removeprefix("/").lower()
    befehle = sound_einstellungen()["befehle"]
    if not re.fullmatch(r"[a-z0-9äöüß_-]{1,32}", name):
        raise ValueError("Erlaubt sind 1 bis 32 Buchstaben, Zahlen, - und _, ohne Leerzeichen.")
    vergeben = {b.name for b in (*bot.heim_befehle, *proxmox_befehle())} | UEBERALL
    if name in befehle or name in vergeben:
        raise ValueError(f"/{name} gibt es schon.")
    if len(befehle) >= SOUND_BEFEHLE_HOECHSTENS:
        raise ValueError(f"Mehr als {SOUND_BEFEHLE_HOECHSTENS} Soundbefehle gehen nicht.")
    bot.tree.add_command(sound_befehl(name))
    try:
        sofort = await anmelden_mit_frist()
    except discord.HTTPException as fehler:
        hinweis(f"/{name} nicht angemeldet: {fehler}")
        bot.tree.remove_command(name)
        raise ValueError("Discord hat den Befehl abgelehnt. Versuch es später noch einmal.") from None
    sound_einstellungen_schreiben(befehle=[*befehle, name])
    return name, sofort


async def soundbefehl_loeschen(name: str) -> None:
    """Entfernt den Befehl samt seinen Sounds."""
    befehle = sound_einstellungen()["befehle"]
    if name not in befehle:
        raise ValueError("Diesen Befehl gibt es nicht.")
    entfernt = bot.tree.remove_command(name)
    try:
        await anmelden_mit_frist()
    except discord.HTTPException as fehler:
        hinweis(f"/{name} nicht entfernt: {fehler}")
        if entfernt:
            bot.tree.add_command(entfernt)
        raise ValueError("Discord hat das abgelehnt. Versuch es später noch einmal.") from None
    sound_einstellungen_schreiben(befehle=[b for b in befehle if b != name])
    for s in sounds_lesen(name):
        sound_loeschen(s["id"])


def sounds_lesen(befehl: str | None = None) -> list[dict]:
    """Alle Sounds oder nur die eines Befehls."""
    try:
        liste = json.loads((SOUNDORDNER / "liste.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    for s in liste:
        s.setdefault("befehl", "aidaa")  # aus der Zeit, als es nur einen Befehl gab
    return [s for s in liste if befehl in (None, s["befehl"])]


def sounds_schreiben(liste: list[dict]) -> None:
    SOUNDORDNER.mkdir(exist_ok=True)
    neu = SOUNDORDNER / "liste.neu"
    neu.write_text(json.dumps(liste, ensure_ascii=False), encoding="utf-8")
    os.replace(neu, SOUNDORDNER / "liste.json")


async def ffmpeg(*optionen: str) -> bytes:
    from imageio_ffmpeg import get_ffmpeg_exe

    p = await asyncio.create_subprocess_exec(
        # -protocol_whitelist: eine präparierte Datei darf nichts nachladen
        get_ffmpeg_exe(), "-nostdin", "-v", "error", "-y", "-protocol_whitelist", "file,pipe",
        *optionen,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        ausgabe, fehler = await asyncio.wait_for(p.communicate(), 90)
    except asyncio.TimeoutError:
        p.kill()
        await p.wait()
        raise ValueError("Das Umwandeln hat zu lange gedauert.") from None
    if p.returncode:
        hinweis(f"ffmpeg: {fehler.decode(errors='replace')[-300:]}")
        raise ValueError("Die Datei enthält keinen lesbaren Ton.")
    return ausgabe


async def sound_hinzufuegen(name: str, quelle: Path, befehl: str) -> dict:
    """Wandelt eine Audiodatei in das Format der Discord-Sprachnachrichten um."""
    liste = sounds_lesen()
    if len(liste) >= SOUND_ANZAHL:
        raise ValueError(f"Mehr als {SOUND_ANZAHL} Sounds gehen nicht. Lösche zuerst einen.")
    if any(s["name"].lower() == name.lower() and s["befehl"] == befehl for s in liste):
        raise ValueError(f"Bei /{befehl} gibt es diesen Namen schon.")
    SOUNDORDNER.mkdir(exist_ok=True)
    kennung = secrets.token_hex(6)
    ziel = SOUNDORDNER / f"{kennung}.ogg"
    try:
        await ffmpeg(
            "-i", str(quelle), "-t", str(SOUND_SEKUNDEN), "-map", "0:a:0", "-map_metadata", "-1",
            "-ac", "2", "-ar", "48000", "-c:a", "libopus", "-b:a", "64k", str(ziel),
        )
        roh = await ffmpeg("-i", str(ziel), "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1")
        werte = array.array("h", roh[: len(roh) // 2 * 2])
        if sys.byteorder == "big":
            werte.byteswap()
        dauer = len(werte) / 8000
        if dauer < 0.1:
            raise ValueError("Die Datei ist zu kurz oder leer.")
    except BaseException:
        ziel.unlink(missing_ok=True)
        raise
    # Wellenform: höchstens 256 Balken, der lauteste ist 255
    balken = min(256, max(1, int(dauer * 10)))
    breite = max(1, len(werte) // balken)
    spitzen = [max(map(abs, werte[i * breite : (i + 1) * breite]), default=0) for i in range(balken)]
    lauteste = max(spitzen) or 1
    eintrag = {
        "id": kennung,
        "name": name,
        "befehl": befehl,
        "dauer": round(dauer, 2),
        "wellen": base64.b64encode(bytes(w * 255 // lauteste for w in spitzen)).decode(),
    }
    sounds_schreiben([*sounds_lesen(), eintrag])
    return eintrag


def sound_loeschen(kennung: str) -> dict | None:
    liste = sounds_lesen()
    eintrag = next((s for s in liste if s["id"] == kennung), None)
    if eintrag:
        sounds_schreiben([s for s in liste if s["id"] != kennung])
        (SOUNDORDNER / f"{eintrag['id']}.ogg").unlink(missing_ok=True)
    return eintrag


async def sprachnachricht_senden(kanal_id: int, sound: dict) -> None:
    # discord.py kann noch keine Sprachnachrichten, deshalb direkt über die Discord-API
    daten = (SOUNDORDNER / f"{sound['id']}.ogg").read_bytes()
    datei = discord.File(io.BytesIO(daten), filename="voice-message.ogg")
    inhalt = {
        "flags": 1 << 13,  # IS_VOICE_MESSAGE
        "attachments": [
            {
                "id": 0,
                "filename": "voice-message.ogg",
                "duration_secs": sound["dauer"],
                "waveform": sound["wellen"],
            }
        ],
    }
    formular = [
        {"name": "payload_json", "value": json.dumps(inhalt), "content_type": "application/json"},
        {
            "name": "files[0]",
            "value": datei.fp,
            "filename": "voice-message.ogg",
            "content_type": "audio/ogg",
        },
    ]
    weg = discord.http.Route("POST", "/channels/{channel_id}/messages", channel_id=kanal_id)
    await bot.http.request(weg, files=[datei], form=formular)


sound_zuletzt: dict[int, float] = {}


async def sound_schicken(interaction: discord.Interaction, befehl: str, sound: str | None) -> None:
    liste = sounds_lesen(befehl)
    if not liste:
        await nur_ich_sehe(interaction, f"Für /{befehl} gibt es noch keine Sounds.")
        return
    if sound:
        gesucht = sound.strip().lower()
        gewaehlt = next((s for s in liste if gesucht in (s["id"], s["name"].lower())), None)
        if gewaehlt is None:
            await nur_ich_sehe(interaction, "Diesen Sound gibt es nicht. Bitte aus der Liste auswählen.")
            return
    else:
        gewaehlt = random.choice(liste)
    # Die Nachricht kommt vom Bot, deshalb müssen die Rechte der Person selbst geprüft werden
    if not (interaction.permissions.send_messages and interaction.permissions.send_voice_messages):
        await nur_ich_sehe(interaction, "Du darfst in diesem Kanal keine Sprachnachrichten schicken.")
        return
    jetzt = time.monotonic()
    pause = sound_einstellungen()["pause"]
    warten = sound_zuletzt.get(interaction.user.id, -float("inf")) + pause - jetzt
    if warten > 0:
        await nur_ich_sehe(interaction, f"Warte noch {int(warten) + 1} Sekunden.")
        return
    for nutzer in [n for n, t in sound_zuletzt.items() if t < jetzt - pause]:
        del sound_zuletzt[nutzer]
    sound_zuletzt[interaction.user.id] = jetzt
    await interaction.response.defer(ephemeral=True)
    try:
        await sprachnachricht_senden(interaction.channel_id, gewaehlt)
    except discord.Forbidden:
        await interaction.followup.send(
            "Mir fehlt in diesem Kanal ein Recht. Ich brauche „Nachrichten senden“, "
            "„Dateien anhängen“ und „Sprachnachrichten senden“."
        )
    except (discord.HTTPException, OSError) as fehler:
        hinweis(f"Sprachnachricht: {fehler}")
        await interaction.followup.send("Das hat nicht geklappt.")
    else:
        await interaction.delete_original_response()


def sound_befehl(befehl: str) -> app_commands.Command:
    @app_commands.command(name=befehl, description="Schickt einen Sound als Sprachnachricht")
    @app_commands.describe(sound="Ohne Angabe kommt ein zufälliger")
    @app_commands.guild_only()
    async def ausfuehren(interaction: discord.Interaction, sound: str | None = None) -> None:
        await sound_schicken(interaction, befehl, sound)

    @ausfuehren.autocomplete("sound")
    async def vorschlaege(
        interaction: discord.Interaction, eingabe: str
    ) -> list[app_commands.Choice[str]]:
        return [
            app_commands.Choice(name=s["name"], value=s["id"])
            for s in sorted(sounds_lesen(befehl), key=lambda s: s["name"].lower())
            if eingabe.lower() in s["name"].lower()
        ][:25]

    return ausfuehren


# ---------- Für jeden Discord-Server: Nützliches ----------


@bot.tree.command(name="langsam", description="Legt fest, wie oft man in diesem Kanal schreiben darf")
@app_commands.describe(sekunden="Wartezeit zwischen zwei Nachrichten, 0 = aus")
@app_commands.guild_only()
@app_commands.default_permissions(manage_channels=True)
async def langsam(
    interaction: discord.Interaction, sekunden: app_commands.Range[int, 0, 21600]
) -> None:
    if not await hat_recht(interaction, "manage_channels", "Kanäle verwalten"):
        return
    try:
        await interaction.channel.edit(slowmode_delay=sekunden, reason=audit(interaction, None))
    except discord.HTTPException:
        await nur_ich_sehe(interaction, "Mir fehlt das Recht „Kanäle verwalten“.")
        return
    await nur_ich_sehe(
        interaction,
        f"Hier geht jetzt eine Nachricht alle {sekunden} Sekunden." if sekunden
        else "Der Langsam-Modus ist aus.",
    )


@bot.tree.command(name="umfrage", description="Startet eine Umfrage")
@app_commands.describe(stunden="Wie lange sie läuft, ohne Angabe 24", mehrere="Mehrere Antworten erlauben")
@app_commands.guild_only()
async def umfrage(
    interaction: discord.Interaction,
    frage: app_commands.Range[str, 1, 300],
    antwort1: app_commands.Range[str, 1, 55],
    antwort2: app_commands.Range[str, 1, 55],
    antwort3: app_commands.Range[str, 1, 55] | None = None,
    antwort4: app_commands.Range[str, 1, 55] | None = None,
    antwort5: app_commands.Range[str, 1, 55] | None = None,
    stunden: app_commands.Range[int, 1, 168] = 24,
    mehrere: bool = False,
) -> None:
    poll = discord.Poll(question=frage, duration=timedelta(hours=stunden), multiple=mehrere)
    for antwort in (antwort1, antwort2, antwort3, antwort4, antwort5):
        if antwort:
            poll.add_answer(text=antwort)
    await interaction.response.send_message(poll=poll)


@bot.tree.command(name="serverinfo", description="Zeigt Infos zu diesem Discord-Server")
@app_commands.guild_only()
async def serverinfo(interaction: discord.Interaction) -> None:
    g = interaction.guild
    anzeige = discord.Embed(title=g.name, color=discord.Color.blurple())
    if g.icon:
        anzeige.set_thumbnail(url=g.icon.url)
    anzeige.add_field(name="Mitglieder", value=str(g.member_count or "?"))
    anzeige.add_field(name="Kanäle", value=f"{len(g.text_channels)} Text, {len(g.voice_channels)} Sprache")
    anzeige.add_field(name="Rollen", value=str(len(g.roles) - 1))
    anzeige.add_field(name="Besitzer", value=f"<@{g.owner_id}>")
    anzeige.add_field(name="Boosts", value=str(g.premium_subscription_count or 0))
    anzeige.add_field(name="Erstellt", value=discord.utils.format_dt(g.created_at, "D"))
    await interaction.response.send_message(embed=anzeige)


@bot.tree.command(name="nutzerinfo", description="Zeigt Infos zu einem Mitglied")
@app_commands.describe(mitglied="Leer lassen = du selbst")
@app_commands.guild_only()
async def nutzerinfo(
    interaction: discord.Interaction, mitglied: discord.Member | None = None
) -> None:
    m = mitglied or interaction.user
    anzeige = discord.Embed(title=m.display_name[:256], description=m.mention, color=m.color)
    anzeige.set_thumbnail(url=m.display_avatar.url)
    if m.joined_at:
        anzeige.add_field(name="Auf dem Server seit", value=discord.utils.format_dt(m.joined_at, "D"))
    anzeige.add_field(name="Konto erstellt", value=discord.utils.format_dt(m.created_at, "D"))
    rollen = [r.mention for r in reversed(m.roles) if not r.is_default()]
    text = " ".join(rollen[:20]) + (f" und {len(rollen) - 20} weitere" if len(rollen) > 20 else "")
    anzeige.add_field(name="Rollen", value=text or "keine", inline=False)
    await interaction.response.send_message(embed=anzeige)


@bot.tree.command(name="hilfe", description="Zeigt, was der Bot hier kann")
@app_commands.guild_only()
async def hilfe(interaction: discord.Interaction) -> None:
    befehle = list(bot.tree.get_commands())
    if interaction.guild_id == bot.heim_id:
        befehle += bot.heim_befehle
    # Nur zeigen, was die Person auch benutzen darf
    zeilen = [
        f"**/{b.name}**: {b.description}"
        for b in sorted(befehle, key=lambda b: b.name)
        if not b.default_permissions or interaction.permissions >= b.default_permissions
    ]
    anzeige = discord.Embed(
        title="Das kannst du hier benutzen",
        description=kuerzen(zeilen, 4000),
        color=discord.Color.blurple(),
    )
    await interaction.response.send_message(embed=anzeige, ephemeral=True)


def proxmox_befehle() -> tuple:
    return (
        container_neustart,
        container_start,
        container_stop,
        server_neustart,
        container_uebersicht,
        backup,
        updates,
        bericht,
    )


# ---------- Übersicht und Bericht ----------


@app_commands.command(name="updates", description="Zeigt verfügbare Updates für Proxmox")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def updates(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    try:
        zeilen, _ = await pruefe_updates(bot.http_session)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as fehler:
        await interaction.followup.send(erklaere_fehler(fehler))
        return
    anzeige = discord.Embed(
        title=f"Updates für {SERVER_NAME}",
        description=kuerzen(zeilen, 2000),
        color=discord.Color.blurple(),
    )
    await interaction.followup.send(embed=anzeige)


@app_commands.command(name="container", description="Zeigt alle Container und VMs mit Auslastung")
@app_commands.guild_only()
async def container_uebersicht(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    try:
        gaeste = await hole_gaeste(bot.http_session)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as fehler:
        await interaction.followup.send(erklaere_fehler(fehler))
        return
    gb = 1024**3
    zeilen = []
    for g in gaeste:
        if g.laeuft:
            ram = f"{g.ram_belegt / gb:.1f} von {g.ram_gesamt / gb:.1f} GB".replace(".", ",")
            zeilen.append(
                f"🟢 **{g.name}** ({g.nummer}), seit {text_laufzeit(g.laufzeit)}\n"
                f"Prozessor {g.cpu:.0f} %, Arbeitsspeicher {ram}"
            )
        else:
            zeilen.append(f"🔴 **{g.name}** ({g.nummer}), aus")
    anzeige = discord.Embed(
        title=f"Container auf {SERVER_NAME}",
        description=kuerzen(zeilen, 4000) or "Keine Container gefunden.",
        color=discord.Color.blurple(),
    )
    await interaction.followup.send(embed=anzeige)


@app_commands.command(name="bericht", description="Prüft jetzt Backups, Festplatten und Updates")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def bericht(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    anzeige, _ = await baue_bericht(bot.http_session, time.time() - 86400)
    await interaction.followup.send(embed=anzeige)


# ---------- Updates: neue Version suchen, kaputte zurücknehmen ----------


def version_zahl(text: str) -> tuple[int, ...]:
    if not re.fullmatch(r"\d{1,4}(\.\d{1,4}){0,3}", text):
        raise ValueError("Die Versionsnummer ist ungültig.")
    return tuple(map(int, text.split(".")))


async def neue_version_suchen() -> dict | None:
    """Schaut auf GitHub nach. Gibt version und neu zurück, wenn es etwas Neueres gibt."""
    async with bot.http_session.get(VERSION_ADRESSE) as antwort:
        antwort.raise_for_status()
        daten = json.loads(await antwort.text())
    version = str(daten["version"])
    neuer = version_zahl(version) > version_zahl(VERSION)
    neu = [str(n)[:300] for n in daten.get("neu", [])[:20]]
    bot.neue_version = {"version": version, "neu": neu} if neuer else None
    return bot.neue_version


def update_stand() -> dict | None:
    try:
        return json.loads(UPDATEDATEI.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def update_stand_schreiben(stand: dict) -> None:
    UPDATEDATEI.write_text(json.dumps(stand), encoding="utf-8")


async def update_bestaetigen() -> None:
    """Läuft die neue Version eine Minute lang, gilt sie als in Ordnung."""
    if update_stand() is None:
        return
    await asyncio.sleep(60)
    UPDATEDATEI.unlink(missing_ok=True)
    protokoll("gut", f"Version {VERSION} läuft")


def update_zuruecknehmen() -> bool:
    """Zählt die Starts nach einem Update. Beim vierten ohne Erfolg kommt die alte Version zurück."""
    stand = update_stand()
    if stand is None:
        return False
    stand["starts"] = int(stand.get("starts", 0)) + 1
    update_stand_schreiben(stand)
    if stand["starts"] <= 3:
        return False
    for name in stand.get("dateien", []):
        alt = ORDNER / "vorher" / Path(name).name
        if alt.exists():
            shutil.copy2(alt, ORDNER / alt.name)
    UPDATEDATEI.unlink(missing_ok=True)
    hinweis(f"Version {VERSION} ist mehrmals abgestürzt. Die vorherige Version läuft wieder.")
    protokoll("warnung", f"Version {VERSION} zurückgenommen, sie ist mehrmals abgestürzt")
    return True


def kein_netz() -> None:
    """Ohne Internet kann auch eine gute Version nicht starten, das zählt nicht als Absturz."""
    stand = update_stand()
    if stand:
        stand["starts"] = max(0, int(stand.get("starts", 1)) - 1)
        update_stand_schreiben(stand)


def main() -> None:
    if update_zuruecknehmen():
        sys.exit("Die vorherige Version ist wieder da. Der Bot startet neu.")
    if not TOKEN:
        sys.exit("In der Datei .env fehlt der DISCORD_TOKEN.")
    if PVE_URL and not (PVE_NODE and PVE_TOKEN and PVE_FINGERPRINT):
        sys.exit("Für Proxmox müssen alle vier PROXMOX-Zeilen in der .env ausgefüllt sein.")
    try:
        logging.getLogger("discord").addHandler(FehlerSammler(logging.WARNING))
        bot.run(TOKEN)
    except (aiohttp.ClientConnectionError, asyncio.TimeoutError, discord.DiscordServerError) as fehler:
        kein_netz()
        sys.exit(f"Discord ist nicht erreichbar: {type(fehler).__name__}")
    except discord.LoginFailure:
        kein_netz()
        sys.exit("Discord lehnt den Token ab. Bitte in der .env prüfen.")


if __name__ == "__main__":
    main()
