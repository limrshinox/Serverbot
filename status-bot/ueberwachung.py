"""Warnungen und der Morgenbericht."""

import asyncio
import json
import socket
import time
from datetime import datetime
from urllib.parse import quote

import aiohttp
import discord

import darstellung
import datenbank
import konfig
import laufwerke
import pve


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
        if not konfig.WARNDATEI.exists():
            return
        try:
            daten = json.loads(konfig.WARNDATEI.read_text(encoding="utf-8"))
            if not isinstance(daten, dict):
                raise ValueError
        except ValueError:
            datenbank.hinweis("warnungen.json ist beschädigt. Bitte /warnungen neu einstellen.")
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
        konfig.schreiben(konfig.WARNDATEI, daten)

    def melde(self, was: str, schlecht: bool, warnung: str, entwarnung: str, minuten: int = 3) -> None:
        """Warnt erst, wenn das Problem mehrere Minuten am Stück besteht."""
        if schlecht:
            self.zaehler[was] = self.zaehler.get(was, 0) + 1
            if was in self.aktiv or self.zaehler[was] < minuten:
                return
            self.aktiv.add(was)
            self.offen.append(f"⚠️ {warnung}")
            datenbank.protokoll("warnung", warnung)
        else:
            self.zaehler.pop(was, None)
            if was not in self.aktiv:
                return
            self.aktiv.discard(was)
            self.offen.append(f"✅ {entwarnung}")
            datenbank.protokoll("gut", entwarnung)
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
        heute = jetzt.replace(hour=konfig.BERICHT_STUNDE % 24, minute=0, second=0, microsecond=0)
        return jetzt >= heute and self.letzter_bericht < heute.timestamp()


async def pruefe_werte(session: aiohttp.ClientSession, warn: Warnungen) -> None:
    grad = pve.eigene_temperatur()
    if grad is not None:
        warn.melde(
            "temperatur",
            grad >= (konfig.WARN_TEMP - 5 if "temperatur" in warn.aktiv else konfig.WARN_TEMP),
            f"**{socket.gethostname()}** ist {grad:.0f} °C heiß.",
            f"**{socket.gethostname()}** ist wieder bei {grad:.0f} °C.",
        )
    extra = await laufwerke.stand()
    warn.melde(
        "stick",
        extra.fehlt,
        "Der **USB-Stick** für die Sicherungen ist nicht da.",
        "Der **USB-Stick** ist wieder da.",
    )
    for laufwerk in extra.laufwerke:
        warn.melde_prozent(
            f"laufwerk:{laufwerk.ort}",
            laufwerk.name,
            laufwerk.belegt / max(laufwerk.gesamt, 1) * 100,
            konfig.WARN_PLATTE,
        )

    ergebnisse = await asyncio.gather(*(pve.dienst_laeuft(session, url) for _, url in konfig.DIENSTE))
    for (name, _), laeuft in zip(konfig.DIENSTE, ergebnisse):
        warn.melde(f"dienst:{name}", not laeuft, f"**{name}** antwortet nicht.", f"**{name}** läuft wieder.")

    warn.melde(
        "proxmox",
        bool(konfig.PVE_PROBLEM),
        f"**{konfig.SERVER_NAME}** wird nicht überwacht. {konfig.PVE_PROBLEM}",
        f"**{konfig.SERVER_NAME}** wird wieder überwacht.",
    )
    if konfig.PVE_PROBLEM:
        return
    try:
        s = await pve.hole_status(session)
        speicher = await pve.proxmox(session, "GET", "storage") if konfig.PVE_URL else []
    except Exception as fehler:
        datenbank.hinweis(f"Serverabfrage fehlgeschlagen: {type(fehler).__name__}: {fehler}")
        s = None
    warn.melde(
        "server",
        s is None,
        f"**{konfig.SERVER_NAME}** antwortet nicht.",
        f"**{konfig.SERVER_NAME}** ist wieder da.",
    )
    if s is None:
        return

    warn.melde_prozent(
        "ram", "Arbeitsspeicher", s.ram_belegt / s.ram_gesamt * 100, konfig.WARN_RAM, minuten=10
    )
    warn.melde_prozent("platte", "Systemplatte", s.platte_belegt / s.platte_gesamt * 100, konfig.WARN_PLATTE)
    for sp in speicher:
        # "local" liegt auf der Systemplatte und ist damit schon geprüft
        if sp["storage"] == "local" or not sp.get("active") or not sp.get("total"):
            continue
        warn.melde_prozent(
            f"speicher:{sp['storage']}",
            f"Speicher {sp['storage']}",
            sp["used"] / sp["total"] * 100,
            konfig.WARN_PLATTE,
        )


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
    aufgaben = await pve.proxmox(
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
    for platte in await pve.proxmox(session, "GET", "disks/list", sekunden=60):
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
                smart = await pve.proxmox(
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
        pakete = await pve.proxmox(session, "GET", "apt/update", sekunden=60)
    except aiohttp.ClientResponseError as fehler:
        if fehler.status != 403:
            raise
        return ["⚪ Proxmox erlaubt die Abfrage nicht, siehe ANLEITUNG.md."], []
    if not pakete:
        return ["✅ Alles aktuell."], []
    pakete.sort(key=lambda p: (p.get("Origin") != "Proxmox", p["Package"]))
    zeilen = [f"🔄 {len(pakete)} Updates verfügbar" if len(pakete) > 1 else "🔄 1 Update verfügbar"]
    zeilen += [f"{p['Package']}: {p.get('OldVersion') or 'neu'} → {p['Version']}" for p in pakete]
    return zeilen, []


async def baue_bericht(session: aiohttp.ClientSession, seit: float) -> tuple[discord.Embed, list[str]]:
    teile = await asyncio.gather(
        pruefe_backups(session, seit),
        pruefe_platten(session),
        pruefe_updates(session),
        return_exceptions=True,
    )
    anzeige = discord.Embed(title=f"📋 Bericht für {konfig.SERVER_NAME}")
    probleme: list[str] = []
    for name, teil in zip(("Backups", "Festplatten", "Updates"), teile):
        if isinstance(teil, BaseException):
            datenbank.hinweis(f"Bericht, {name}: {type(teil).__name__}: {teil}")
            zeilen = ["❌ Konnte nicht abgefragt werden."]
            probleme.append(f"abfrage:{name}")
        else:
            zeilen, neue = teil
            probleme += neue
        anzeige.add_field(name=name, value=darstellung.kuerzen(zeilen, 1024), inline=False)
    anzeige.color = discord.Color.orange() if probleme else discord.Color.green()
    anzeige.timestamp = discord.utils.utcnow()
    return anzeige, probleme
