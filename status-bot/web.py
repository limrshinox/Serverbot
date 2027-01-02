"""Weboberfläche des Status-Bots. Wird von bot.py gestartet.

Passwort festlegen oder ändern:  .venv/bin/python web.py
"""

import asyncio
import getpass
import hashlib
import hmac
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import sys
import tempfile
import time
import traceback
import zipfile
import zlib
from pathlib import Path

import aiohttp
import discord
from aiohttp import web

import darstellung
import datenbank
import homelab
import kern
import konfig
import laufwerke
import pve
import raspberry
import sicherung
import soundbefehle
import ueberwachung
import versionen

ORDNER = Path(__file__).resolve().parent
PASSWORTDATEI = ORDNER / "web.json"
SEITE = ORDNER / "web.html"
PROJEKT_ZIP = "https://codeload.github.com/limrshinox/Serverbot/zip/refs/heads/main"
LINKDATEI = ORDNER / "links.json"
# Nur diese Dateien darf ein Update ersetzen, Token und Einstellungen nie
UPDATE_DATEIEN = {"requirements.txt", "env-vorlage.txt", "install-pi.sh", "ANLEITUNG.md", "start.bat"}
UPDATE_PFLICHT = {"bot.py", "kern.py", "web.py", "web.html", "requirements.txt"}
COOKIE = "overwatch"
ALS_ROOT = () if getattr(os, "geteuid", lambda: 1)() == 0 else ("sudo", "-n")
ANGEMELDET_BLEIBEN = 30 * 86400
FEHLER = (aiohttp.ClientError, asyncio.TimeoutError, ValueError)

# Nur Heimnetz, der Pi selbst und Tailscale (100.64.0.0/10)
ERLAUBTE_NETZE = [
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "100.64.0.0/10")
]


# ---------- Passwort und Anmeldung ----------


def hash_passwort(passwort: str, salz: str) -> str:
    return hashlib.scrypt(passwort.encode(), salt=bytes.fromhex(salz), n=2**14, r=8, p=1).hex()


def passwort_speichern(passwort: str) -> None:
    salz = secrets.token_hex(16)
    daten = {
        "salz": salz,
        "hash": hash_passwort(passwort, salz),
        # neuer Schlüssel: alle bisherigen Anmeldungen werden ungültig
        "schluessel": secrets.token_hex(32),
    }
    privat_schreiben(PASSWORTDATEI, json.dumps(daten))


def privat_schreiben(datei: Path, text: str) -> None:
    """Schreibt so, dass nur der eigene Benutzer lesen darf und nie eine halbe Datei bleibt."""
    neu = datei.with_name(datei.name + ".neu")
    neu.unlink(missing_ok=True)
    griff = os.open(neu, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(griff, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(neu, datei)


class Web:
    def __init__(self) -> None:
        self.zugang = json.loads(PASSWORTDATEI.read_text(encoding="utf-8"))
        self.fehlversuche: dict[str, list[float]] = {}
        self.aufgaben: list[dict] = []
        self.laufend: set[asyncio.Task] = set()
        self.uebersicht_cache: tuple[float, dict] | None = None
        self.uebersicht_sperre = asyncio.Lock()
        self.env_sperre = asyncio.Lock()
        self.update_sperre = asyncio.Lock()
        self.sound_sperre = asyncio.Lock()
        self.freigaben: dict[str, float] = {}

    @property
    def session(self) -> aiohttp.ClientSession:
        return kern.bot.http_session

    # ----- Anmeldung -----

    def unterschrift(self, ablauf: str) -> str:
        return hmac.new(bytes.fromhex(self.zugang["schluessel"]), ablauf.encode(), hashlib.sha256).hexdigest()

    def angemeldet(self, request: web.Request) -> bool:
        ablauf, _, unterschrift = request.cookies.get(COOKIE, "").partition(".")
        if not ablauf.isascii() or not ablauf.isdigit() or not unterschrift.isascii():
            return False
        return hmac.compare_digest(unterschrift, self.unterschrift(ablauf)) and (int(ablauf) > time.time())

    async def passwort_pruefen(self, request: web.Request) -> web.Response | None:
        """Gibt None zurück, wenn das Passwort stimmt, sonst die Fehlerantwort."""
        jetzt = time.time()
        wer = request.remote or "?"
        versuche = [t for t in self.fehlversuche.get(wer, []) if t > jetzt - 300]
        if len(versuche) >= 5:
            return fehler("Zu viele Versuche. Warte fünf Minuten.", 429)
        # vor dem Prüfen eintragen, damit gleichzeitige Anfragen mitzählen
        self.fehlversuche[wer] = versuche + [jetzt]
        passwort = str((await lies_json(request)).get("passwort", ""))[:200]
        gehasht = await asyncio.to_thread(hash_passwort, passwort, self.zugang["salz"])
        if not hmac.compare_digest(gehasht, self.zugang["hash"]):
            datenbank.protokoll("warnung", f"Weboberfläche: falsches Passwort von {wer}")
            return fehler("Das Passwort stimmt nicht.", 403)
        self.fehlversuche.pop(wer, None)
        return None

    async def login(self, request: web.Request) -> web.Response:
        problem = await self.passwort_pruefen(request)
        if problem:
            return problem
        jetzt = time.time()
        ablauf = str(int(jetzt + ANGEMELDET_BLEIBEN))
        antwort = web.json_response({"ok": True})
        antwort.set_cookie(
            COOKIE,
            f"{ablauf}.{self.unterschrift(ablauf)}",
            max_age=ANGEMELDET_BLEIBEN,
            httponly=True,
            samesite="Strict",
        )
        return antwort

    async def logout(self, request: web.Request) -> web.Response:
        antwort = web.json_response({"ok": True})
        antwort.del_cookie(COOKIE)
        return antwort

    async def freigabe(self, request: web.Request) -> web.Response:
        """Passwort noch einmal eingeben, gilt für genau eine heikle Aktion."""
        problem = await self.passwort_pruefen(request)
        if problem:
            return problem
        jetzt = time.monotonic()
        self.freigaben = {k: t for k, t in self.freigaben.items() if t > jetzt}
        schein = secrets.token_urlsafe(24)
        self.freigaben[schein] = jetzt + 120
        return web.json_response({"freigabe": schein})

    def freigegeben(self, request: web.Request) -> bool:
        ablauf = self.freigaben.pop(request.headers.get("X-Freigabe", ""), 0)
        return ablauf > time.monotonic()

    @web.middleware
    async def schutz(self, request: web.Request, handler):
        try:
            adresse = ipaddress.ip_address(request.remote or "")
        except ValueError:
            raise web.HTTPForbidden() from None
        if not any(adresse in netz for netz in ERLAUBTE_NETZE):
            raise web.HTTPForbidden(text="Nur aus dem Heimnetz erreichbar.")
        if request.path.startswith("/api/"):
            # Fremde Webseiten können diese Kopfzeile nicht mitschicken
            if request.method == "POST" and request.headers.get("X-Overwatch") != "1":
                return fehler("Anfrage abgelehnt.", 403)
            if request.path != "/api/login" and not self.angemeldet(request):
                return fehler("Bitte anmelden.", 401)
        try:
            antwort = await handler(request)
        except web.HTTPException:
            raise
        except Exception as f:
            datenbank.hinweis(
                f"Weboberfläche {request.path}: {type(f).__name__}: {f}", traceback.format_exc()
            )
            return fehler("Das hat nicht geklappt. Der Fehler steht unter Protokoll.", 500)
        antwort.headers["Cache-Control"] = "no-store"
        antwort.headers["X-Content-Type-Options"] = "nosniff"
        antwort.headers["Referrer-Policy"] = "no-referrer"
        return antwort

    async def seite(self, request: web.Request) -> web.Response:
        nonce = secrets.token_urlsafe(16)
        html = SEITE.read_text(encoding="utf-8").replace("NONCE", nonce)
        return web.Response(
            text=html,
            content_type="text/html",
            headers={
                "Content-Security-Policy": (
                    f"default-src 'none'; script-src 'nonce-{nonce}'; "
                    "style-src 'unsafe-inline'; connect-src 'self'; img-src data:; media-src 'self'; "
                    "form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
                )
            },
        )

    # ----- Anzeige -----

    async def uebersicht(self, request: web.Request) -> web.Response:
        # Mehrere offene Fenster sollen den Server nicht mehrfach abfragen
        async with self.uebersicht_sperre:
            if not self.uebersicht_cache or self.uebersicht_cache[0] < time.monotonic() - 5:
                self.uebersicht_cache = (time.monotonic(), await self.sammeln())
        return web.json_response({**self.uebersicht_cache[1], "aufgaben": self.aufgaben})

    async def sammeln(self) -> dict:
        dienste, status, speicher, gaeste = await asyncio.gather(
            asyncio.gather(*(pve.dienst_laeuft(self.session, url) for _, url in konfig.DIENSTE)),
            pve.hole_status(self.session),
            pve.proxmox(self.session, "GET", "storage") if konfig.PVE_URL else nichts(),
            pve.hole_gaeste(self.session) if konfig.PVE_URL else nichts(),
            return_exceptions=True,
        )
        daten = {
            "name": konfig.SERVER_NAME,
            "proxmox": bool(konfig.PVE_URL),
            "online": not isinstance(status, BaseException),
            "geraet": {"name": socket.gethostname(), "temperatur": pve.eigene_temperatur()},
            "links": self.links(),
            "grenzen": {"temperatur": konfig.WARN_TEMP, "platte": konfig.WARN_PLATTE, "ram": konfig.WARN_RAM},
            "warnungen": bool(kern.bot.warn.kanal),
            "dienste": [],
            "platten": [],
            "gaeste": [],
        }
        probleme = []
        if not isinstance(dienste, BaseException):
            for (name, _), laeuft in zip(konfig.DIENSTE, dienste):
                daten["dienste"].append({"name": name, "laeuft": laeuft})
                if not laeuft:
                    probleme.append(f"{name} antwortet nicht")
        if daten["online"]:
            daten["laufzeit"] = darstellung.text_laufzeit(status.laufzeit)
            daten["hundejahre"] = darstellung.text_hundejahre(status.laufzeit)
            daten["katzenjahre"] = darstellung.text_katzenjahre(status.laufzeit)
            daten["cpu"] = status.cpu
            daten["ram"] = {"belegt": status.ram_belegt, "gesamt": status.ram_gesamt}
            daten["platten"].append(
                {
                    "name": "Systemplatte",
                    "belegt": status.platte_belegt,
                    "gesamt": status.platte_gesamt,
                }
            )
            if status.ram_belegt / status.ram_gesamt * 100 >= konfig.WARN_RAM:
                probleme.append("Arbeitsspeicher fast voll")
        else:
            probleme.insert(0, konfig.PVE_PROBLEM or f"{konfig.SERVER_NAME} antwortet nicht")
        grad = daten["geraet"]["temperatur"]
        if grad is not None and grad >= konfig.WARN_TEMP:
            probleme.append(f"{daten['geraet']['name']} ist {grad:.0f} °C heiß")
        if isinstance(speicher, list):
            daten["platten"] += [
                {"name": s["storage"], "belegt": s["used"], "gesamt": s["total"]}
                for s in speicher
                if s["storage"] != "local" and s.get("active") and s.get("total")
            ]
        extra = await laufwerke.stand()
        daten["platten"] += [
            {"name": x.name, "belegt": x.belegt, "gesamt": x.gesamt} for x in extra.laufwerke if x.gesamt
        ]
        if extra.fehlt:
            probleme.append("USB-Stick für die Sicherungen ist nicht da")
        for platte in daten["platten"]:
            if platte["belegt"] / platte["gesamt"] * 100 >= konfig.WARN_PLATTE:
                probleme.append(f"{platte['name']} fast voll")
        if isinstance(gaeste, list):
            daten["gaeste"] = [
                {
                    "pfad": g.pfad,
                    "nummer": g.nummer,
                    "name": g.name,
                    "art": "Container" if g.art == "lxc" else "VM",
                    "laeuft": g.laeuft,
                    "laufzeit": darstellung.text_laufzeit(g.laufzeit),
                    "cpu": g.cpu,
                    "ram": {"belegt": g.ram_belegt, "gesamt": g.ram_gesamt},
                    "eigener": pve.ist_eigener_container(g),
                }
                for g in gaeste
            ]
        daten["probleme"] = probleme
        return daten

    async def verlauf(self, request: web.Request) -> web.Response:
        tage = 7 if request.query.get("tage") == "7" else 1
        werte = await asyncio.to_thread(datenbank.verlauf_lesen, tage * 86400)
        spanne = time.time() - werte[0][0] if werte else 0
        schritt = 60 if spanne < 3 * 3600 else 300 if spanne <= 86400 else 1800
        temperatur = await asyncio.to_thread(datenbank.temperatur_lesen, tage * 86400)
        return web.json_response(
            {
                "schritt": schritt,
                "punkte": mittelwerte(werte, schritt),
                "temperatur": mittelwerte(temperatur, schritt),
            }
        )

    async def protokoll(self, request: web.Request) -> web.Response:
        return web.json_response(await asyncio.to_thread(datenbank.protokoll_lesen))

    async def bericht(self, request: web.Request) -> web.Response:
        if not konfig.PVE_URL:
            return fehler("Der Bericht kommt, sobald Proxmox eingerichtet ist.", 409)
        teile = await asyncio.gather(
            ueberwachung.pruefe_backups(self.session, time.time() - 86400),
            ueberwachung.pruefe_platten(self.session),
            ueberwachung.pruefe_updates(self.session),
            return_exceptions=True,
        )
        namen = ("Backups, letzte 24 Stunden", "Festplatten", "Updates")
        return web.json_response(
            [
                {
                    "name": name,
                    "zeilen": ["❌ Konnte nicht abgefragt werden."]
                    if isinstance(teil, BaseException)
                    else teil[0],
                }
                for name, teil in zip(namen, teile)
            ]
        )

    # ----- Schalten -----

    async def aktion(self, request: web.Request) -> web.Response:
        daten = await lies_json(request)
        aktion = daten.get("aktion")
        if not konfig.PVE_URL:
            return fehler("Dafür muss zuerst Proxmox eingerichtet sein.", 409)
        gast = None
        if aktion in ("neustart", "start", "stop", "backup"):
            try:
                gaeste = await pve.hole_gaeste(self.session)
            except FEHLER as f:
                return fehler(pve.erklaere_fehler(f), 502)
            gast = next((g for g in gaeste if g.pfad == daten.get("pfad")), None)
            if gast is None:
                return fehler("Diesen Container gibt es nicht mehr.", 404)
            if aktion == "stop" and pve.ist_eigener_container(gast):
                return fehler("Darin läuft der Bot selbst. Das geht nur in Proxmox.", 409)
        elif aktion != "server-neustart":
            return fehler("Unbekannte Aktion.", 400)
        elif not self.freigegeben(request):
            return fehler("Bitte das Passwort noch einmal eingeben.", 403)
        name = gast.name if gast else konfig.SERVER_NAME
        if any(a["name"] == name and a["laeuft"] for a in self.aufgaben):
            return fehler(f"Für {name} läuft gerade schon etwas.", 409)

        was = {
            "start": "Einschalten",
            "stop": "Ausschalten",
            "backup": "Backup",
        }.get(aktion, "Neustart")
        datenbank.protokoll("aktion", f"{was} von {name} (Weboberfläche, {request.remote})")
        aufgabe = {
            "id": secrets.token_hex(4),
            "name": name,
            "laeuft": True,
            "text": f"⏳ {name}: {'Backup läuft' if aktion == 'backup' else 'wird ausgeführt'} ...",
        }
        self.aufgaben = [aufgabe] + self.aufgaben[:4]
        task = asyncio.create_task(self.ausfuehren(aufgabe, gast, aktion))
        self.laufend.add(task)
        task.add_done_callback(self.laufend.discard)
        return web.json_response(aufgabe)

    async def ausfuehren(self, aufgabe: dict, gast, aktion: str) -> None:
        try:
            if aktion == "backup":
                ziel = await pve.backup_ziel(self.session)
                if ziel is None:
                    text = "❌ In Proxmox ist kein Speicher für Backups eingerichtet."
                else:
                    upid = await homelab.starte_backup(gast, ziel["storage"])
                    text = await homelab.warte_auf_backup(gast, upid)
            else:
                text = await homelab.schalte(gast, "neustart" if gast is None else aktion)
        except FEHLER as f:
            text = "❌ " + pve.erklaere_fehler(f)
        except Exception as f:
            datenbank.hinweis(f"Weboberfläche: {type(f).__name__}: {f}")
            text = "❌ Das hat nicht geklappt. Details stehen im Protokoll des Bots."
        aufgabe["text"] = text.replace("**", "")
        datenbank.protokoll("warnung" if text[0] in "❌⚠" else "gut", text.lstrip("❌⚠️✅🟢🔴🔄 "))
        aufgabe["laeuft"] = False
        self.uebersicht_cache = None

    # ----- Einstellungen -----

    async def einstellungen(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "name": konfig.SERVER_NAME,
                "dienste": [{"name": n, "adresse": a} for n, a in konfig.DIENSTE],
                "platte": konfig.WARN_PLATTE,
                "ram": konfig.WARN_RAM,
                "stunde": konfig.BERICHT_STUNDE,
                "temperatur": konfig.WARN_TEMP,
                "links": self.links(),
            }
        )

    async def einstellungen_speichern(self, request: web.Request) -> web.Response:
        daten = await lies_json(request)
        try:
            name = sauber(daten["name"], "Name", 60)
            dienste = lies_adressen(daten["dienste"])
            links = lies_adressen(daten["links"])
            if any("=" in n or ";" in n + a for n, a in dienste):
                raise ValueError("= und ; sind bei Diensten nicht erlaubt.")
            temperatur = ganzzahl(daten["temperatur"], 50, 100, "Warnung bei Temperatur")
            platte = ganzzahl(daten["platte"], 50, 99, "Warnung bei Platten")
            ram = ganzzahl(daten["ram"], 50, 99, "Warnung beim Arbeitsspeicher")
            stunde = ganzzahl(daten["stunde"], 0, 23, "Uhrzeit")
        except ValueError as f:
            return fehler(str(f), 400)
        except (KeyError, TypeError):
            return fehler("Die Angaben sind unvollständig.", 400)
        neu = {
            "SERVER_NAME": name,
            "DIENSTE": "; ".join(f"{n}={a}" for n, a in dienste),
            "WARN_PLATTE": str(platte),
            "WARN_RAM": str(ram),
            "BERICHT_STUNDE": str(stunde),
            "WARN_TEMP": str(temperatur),
        }
        async with self.env_sperre:
            await asyncio.to_thread(env_aendern, konfig.ORDNER / ".env", neu)
            liste = [{"name": n, "adresse": a} for n, a in links]
            privat_schreiben(LINKDATEI, json.dumps(liste, ensure_ascii=False))
        # gilt sofort, ohne Neustart
        weg = {f"dienst:{n}" for n, _ in konfig.DIENSTE} - {f"dienst:{n}" for n, _ in dienste}
        kern.bot.warn.aktiv -= weg
        konfig.SERVER_NAME, konfig.DIENSTE = name, dienste
        konfig.WARN_PLATTE, konfig.WARN_RAM, konfig.BERICHT_STUNDE = platte, ram, stunde
        konfig.WARN_TEMP = temperatur
        datenbank.protokoll("aktion", f"Einstellungen geändert (Weboberfläche, {request.remote})")
        self.uebersicht_cache = None
        return web.json_response({"ok": True})

    def links(self) -> list[dict]:
        try:
            return json.loads(LINKDATEI.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    # ----- Discord -----

    def kanaele(self) -> dict[int, object]:
        """Alle Textkanäle, in denen der Bot schreiben darf."""
        gefunden = {}
        for server in kern.bot.guilds:
            for kanal in server.text_channels:
                rechte = kanal.permissions_for(server.me)
                if rechte.view_channel and rechte.send_messages:
                    gefunden[kanal.id] = kanal
        return gefunden

    async def discord_stand(self, request: web.Request) -> web.Response:
        mehrere = len(kern.bot.guilds) > 1
        # IDs als Text, weil JavaScript so große Zahlen rundet
        return web.json_response(
            {
                "warnkanal": str(kern.bot.warn.kanal or ""),
                "heim": str(kern.bot.heim_id or ""),
                "server": [
                    {"id": str(s.id), "name": s.name, "aus": sorted(kern.bot.ausgeschaltet(s.id))}
                    for s in kern.bot.guilds
                ],
                "bereiche": {k: name for k, (name, _) in kern.BEREICHE.items()},
                "einladung": kern.bot.einladung(),
                "beitritte": kern.bot.sieht_beitritte,
                "kanaele": [
                    {
                        "id": str(k.id),
                        "name": f"#{k.name}" + (f" ({k.guild.name})" if mehrere else ""),
                        "daheim": k.guild.id == kern.bot.heim_id,
                    }
                    for k in self.kanaele().values()
                ],
            }
        )

    async def discord_heim(self, request: web.Request) -> web.Response:
        gewaehlt = str((await lies_json(request)).get("server") or "")
        server = {str(s.id): s for s in kern.bot.guilds}.get(gewaehlt)
        if server is None:
            return fehler("Auf diesem Server ist der Bot nicht.", 404)
        if server.id != kern.bot.heim_id:
            try:
                await kern.bot.heim_setzen(server.id)
            except discord.HTTPException:
                return fehler("Discord hat die Änderung abgelehnt.", 502)
            self.uebersicht_cache = None
            datenbank.protokoll(
                "aktion", f"Heimserver ist jetzt {server.name} (Weboberfläche, {request.remote})"
            )
        return web.json_response({"ok": True})

    async def discord_funktionen(self, request: web.Request) -> web.Response:
        """Schaltet Bereiche für einen Server ein oder aus."""
        daten = await lies_json(request)
        server = {str(s.id): s for s in kern.bot.guilds}.get(str(daten.get("server")))
        aus = daten.get("aus")
        if server is None:
            return fehler("Auf diesem Server ist der Bot nicht.", 404)
        if not isinstance(aus, list) or not all(isinstance(a, str) and a in kern.BEREICHE for a in aus):
            return fehler("Diese Funktion gibt es nicht.", 400)
        kern.bot.server_setzen(server.id, aus=sorted(set(aus)) or None)
        namen = ", ".join(kern.BEREICHE[a][0] for a in sorted(set(aus))) or "nichts"
        datenbank.protokoll(
            "aktion", f"Ausgeschaltet auf {server.name}: {namen} (Weboberfläche, {request.remote})"
        )
        try:
            sofort = await kern.anmelden_mit_frist()
        except discord.HTTPException:
            sofort = False  # die Sperre gilt trotzdem schon, nur die Liste in Discord ist noch alt
        return web.json_response({"ok": True, "sofort": sofort})

    async def discord_warnungen(self, request: web.Request) -> web.Response:
        gewaehlt = str((await lies_json(request)).get("kanal") or "")
        wer = f"Weboberfläche, {request.remote}"
        self.uebersicht_cache = None
        if not gewaehlt:
            homelab.warnungen_ausschalten(wer)
            return web.json_response({"ok": True})
        kanal = {str(i): k for i, k in self.kanaele().items()}.get(gewaehlt)
        if kanal is None:
            return fehler("In diesem Kanal darf der Bot nicht schreiben.", 404)
        if kanal.guild.id != kern.bot.heim_id:
            return fehler("Warnungen gehen nur auf dem Heimserver.", 409)
        try:
            await homelab.warnungen_einschalten(kanal, wer)
        except discord.HTTPException:
            return fehler("Discord hat die Nachricht abgelehnt.", 502)
        return web.json_response({"ok": True})

    async def discord_nachricht(self, request: web.Request) -> web.Response:
        daten = await lies_json(request)
        text = str(daten.get("text") or "").strip()
        kanal = {str(i): k for i, k in self.kanaele().items()}.get(str(daten.get("kanal")))
        if kanal is None:
            return fehler("In diesem Kanal darf der Bot nicht schreiben.", 404)
        if not 1 <= len(text) <= 2000:
            return fehler("Die Nachricht braucht 1 bis 2000 Zeichen.", 400)
        try:
            await kanal.send(text, allowed_mentions=discord.AllowedMentions(everyone=False))
        except discord.HTTPException:
            return fehler("Discord hat die Nachricht abgelehnt.", 502)
        datenbank.protokoll(
            "aktion", f"Nachricht in #{kanal.name} gesendet (Weboberfläche, {request.remote})"
        )
        return web.json_response({"ok": True})

    # ----- Sounds -----

    async def sounds(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                **soundbefehle.sound_einstellungen(),
                "sounds": [
                    {k: s[k] for k in ("id", "name", "dauer", "befehl")} for s in soundbefehle.sounds_lesen()
                ],
            }
        )

    async def sound_datei(self, request: web.Request) -> web.StreamResponse:
        kennung = request.match_info["id"]
        if not any(s["id"] == kennung for s in soundbefehle.sounds_lesen()):
            return fehler("Diesen Sound gibt es nicht.", 404)
        return web.FileResponse(konfig.SOUNDORDNER / f"{kennung}.ogg", headers={"Content-Type": "audio/ogg"})

    async def sound_neu(self, request: web.Request) -> web.Response:
        try:
            name = sauber(request.query.get("name", ""), "Name", 40)
        except ValueError as f:
            return fehler(str(f), 400)
        befehl = request.query.get("befehl")
        if befehl not in soundbefehle.sound_einstellungen()["befehle"]:
            return fehler("Diesen Befehl gibt es nicht.", 400)
        if self.sound_sperre.locked():
            return fehler("Es wird gerade schon ein Sound umgewandelt.", 409)
        async with self.sound_sperre:
            with tempfile.TemporaryDirectory() as ordner:
                quelle = Path(ordner) / "quelle"
                groesse = 0
                with quelle.open("wb") as f:
                    async for stueck in request.content.iter_chunked(65536):
                        groesse += len(stueck)
                        if groesse > 20 * 1024**2:
                            return fehler("Die Datei ist größer als 20 MB.", 413)
                        f.write(stueck)
                try:
                    await soundbefehle.sound_hinzufuegen(name, quelle, befehl)
                except ValueError as f:
                    return fehler(str(f), 400)
                except ImportError:
                    return fehler("Der Umwandler fehlt. Spiele das Update noch einmal ein.", 500)
        datenbank.protokoll(
            "aktion", f"Sound {name} bei /{befehl} hinzugefügt (Weboberfläche, {request.remote})"
        )
        return web.json_response({"ok": True})

    async def soundbefehl(self, request: web.Request) -> web.Response:
        sofort = True
        daten = await lies_json(request)
        name = str(daten.get("name") or "")
        # nicht gleichzeitig mit einem Upload für denselben Befehl
        async with self.sound_sperre:
            try:
                if daten.get("aktion") == "neu":
                    name, sofort = await soundbefehle.soundbefehl_anlegen(name)
                    was = "angelegt"
                elif daten.get("aktion") == "loeschen":
                    await soundbefehle.soundbefehl_loeschen(name)
                    was = "gelöscht"
                else:
                    return fehler("Unbekannte Aktion.", 400)
            except ValueError as f:
                return fehler(str(f), 400)
        datenbank.protokoll("aktion", f"Befehl /{name} {was} (Weboberfläche, {request.remote})")
        return web.json_response({"ok": True, "name": name, "sofort": sofort})

    async def sound_pause(self, request: web.Request) -> web.Response:
        try:
            pause = ganzzahl((await lies_json(request)).get("sekunden"), 0, 3600, "Wartezeit")
        except ValueError as f:
            return fehler(str(f), 400)
        soundbefehle.sound_einstellungen_schreiben(pause=pause)
        datenbank.protokoll(
            "aktion", f"Wartezeit für Sounds: {pause} Sekunden (Weboberfläche, {request.remote})"
        )
        return web.json_response({"ok": True})

    async def sound_weg(self, request: web.Request) -> web.Response:
        eintrag = soundbefehle.sound_loeschen(str((await lies_json(request)).get("id")))
        if eintrag is None:
            return fehler("Diesen Sound gibt es nicht.", 404)
        datenbank.protokoll(
            "aktion",
            f"Sound {eintrag['name']} bei /{eintrag['befehl']} gelöscht (Weboberfläche, {request.remote})",
        )
        return web.json_response({"ok": True})

    # ----- Gerät und Updates -----

    def spaeter_beenden(self) -> None:
        """Beendet den Bot nach der Antwort. systemd startet ihn dann neu."""

        async def beenden() -> None:
            await asyncio.sleep(1)
            await kern.bot.close()

        task = asyncio.create_task(beenden())
        self.laufend.add(task)

    async def geraet(self, request: web.Request) -> web.Response:
        aktion = (await lies_json(request)).get("aktion")
        if not self.freigegeben(request):
            return fehler("Bitte das Passwort noch einmal eingeben.", 403)
        if not os.getenv("INVOCATION_ID"):  # setzt nur systemd
            return fehler("Das geht nur, wenn der Bot als Dienst auf dem Pi läuft.", 409)
        if aktion == "bot":
            datenbank.protokoll("aktion", f"Bot neu gestartet (Weboberfläche, {request.remote})")
            self.spaeter_beenden()
            return web.json_response({"ok": True})
        if aktion != "pi":
            return fehler("Unbekannte Aktion.", 400)
        if await self.pi_laeuft() == "installieren":
            return fehler("Gerade werden Updates installiert. Warte, bis sie fertig sind.", 409)
        datenbank.protokoll("aktion", f"Pi neu gestartet (Weboberfläche, {request.remote})")
        code, ausgabe = await laufen_lassen(*ALS_ROOT, "/usr/bin/systemctl", "reboot")
        if code:
            datenbank.hinweis(f"Pi-Neustart: {ausgabe}")
            return fehler("Der Pi erlaubt das nicht. Führe install-pi.sh noch einmal aus.", 502)
        return web.json_response({"ok": True})

    async def pi_laeuft(self) -> str | None:
        for aufgabe in ("installieren", "pruefen"):
            # während der Arbeit meldet systemd "activating"
            _, stand = await laufen_lassen("systemctl", "is-active", f"overwatch-{aufgabe}.service")
            if stand.strip() in ("activating", "active"):
                return aufgabe
        return None

    async def pi_stand(self, request: web.Request) -> web.Response:
        if not raspberry.PI_SKRIPT.exists():
            return web.json_response({"eingerichtet": False})
        laeuft = await self.pi_laeuft()
        ergebnis = raspberry.pi_ergebnis()
        pakete = [] if laeuft else await raspberry.pi_pakete()
        fehlertext = ""
        if ergebnis.get("ok") is False:
            try:
                text = (raspberry.PI_ORDNER / "protokoll").read_text(encoding="utf-8", errors="replace")
                fehlertext = "\n".join(text.strip().splitlines()[-8:])[-1500:]
            except OSError:
                pass
        return web.json_response(
            {
                "eingerichtet": True,
                "laeuft": laeuft,
                "anzahl": raspberry.anzahl_updates(pakete) if pakete else "",
                "pakete": [
                    {"name": p.name, "alt": p.alt, "neu": p.neu, "sicherheit": p.sicherheit} for p in pakete
                ],
                "ergebnis": ergebnis,
                "fehlertext": fehlertext,
                "neustart": raspberry.pi_neustart_noetig(),
            }
        )

    async def pi_aktion(self, request: web.Request) -> web.Response:
        aktion = (await lies_json(request)).get("aktion")
        if aktion not in ("pruefen", "installieren"):
            return fehler("Unbekannte Aktion.", 400)
        if aktion == "installieren" and not self.freigegeben(request):
            return fehler("Bitte das Passwort noch einmal eingeben.", 403)
        if not raspberry.PI_SKRIPT.exists():
            return fehler("Führe zuerst install-pi.sh auf dem Pi aus.", 409)
        if await self.pi_laeuft():
            return fehler("Es läuft schon etwas. Warte kurz.", 409)
        code, ausgabe = await laufen_lassen(
            *ALS_ROOT, "/usr/bin/systemctl", "start", "--no-block", f"overwatch-{aktion}.service"
        )
        if code:
            datenbank.hinweis(f"Pi-Updates: {ausgabe}")
            return fehler("Der Pi erlaubt das nicht. Führe install-pi.sh noch einmal aus.", 502)
        if aktion == "installieren":
            datenbank.protokoll("aktion", f"Pi-Updates gestartet (Weboberfläche, {request.remote})")
        return web.json_response({"ok": True})

    def update_problem(self, request: web.Request) -> web.Response | None:
        if not self.freigegeben(request):
            return fehler("Bitte das Passwort noch einmal eingeben.", 403)
        if not os.getenv("INVOCATION_ID"):
            return fehler("Das geht nur, wenn der Bot als Dienst auf dem Pi läuft.", 409)
        if self.update_sperre.locked():
            return fehler("Es läuft schon ein Update.", 409)
        return None

    async def update_ausfuehren(self, inhalt: bytes, woher: str, neuer: bool) -> web.Response:
        try:
            dateien = update_lesen(inhalt)
            if neuer:
                version = re.search(rb'^VERSION = "([0-9.]+)"', dateien["bot.py"], re.M)
                zahl = versionen.version_zahl
                if not version or zahl(version[1].decode()) <= zahl(konfig.VERSION):
                    raise ValueError("GitHub liefert noch die alte Version. Versuch es in ein paar Minuten.")
            await update_pruefen(dateien)
        except ValueError as f:
            datenbank.protokoll("warnung", f"Update abgelehnt: {f}")
            return fehler(str(f), 400)
        await asyncio.to_thread(update_einspielen, dateien)
        datenbank.protokoll("system", f"Update eingespielt ({woher})")
        self.spaeter_beenden()
        return web.json_response({"ok": True})

    async def update(self, request: web.Request) -> web.Response:
        problem = self.update_problem(request)
        if problem:
            return problem
        async with self.update_sperre:
            inhalt = await koerper(request, 5 * 1024**2)
            if inhalt is None:
                return fehler("Die Datei ist zu groß.", 413)
            return await self.update_ausfuehren(inhalt, f"ZIP, {request.remote}", False)

    async def version(self, request: web.Request) -> web.Response:
        return web.json_response({"version": konfig.VERSION, "neu": kern.bot.neue_version})

    async def version_suchen(self, request: web.Request) -> web.Response:
        try:
            await versionen.neue_version_suchen()
        except (*FEHLER, KeyError, TypeError):
            return fehler("GitHub ist gerade nicht erreichbar.", 502)
        return await self.version(request)

    async def version_installieren(self, request: web.Request) -> web.Response:
        problem = self.update_problem(request)
        if problem:
            return problem
        async with self.update_sperre:
            inhalt = bytearray()
            try:
                async with self.session.get(PROJEKT_ZIP, timeout=aiohttp.ClientTimeout(total=180)) as antwort:
                    antwort.raise_for_status()
                    async for stueck in antwort.content.iter_chunked(65536):
                        inhalt += stueck
                        if len(inhalt) > 20 * 1024**2:
                            return fehler("Die Datei von GitHub ist zu groß.", 502)
            except (aiohttp.ClientError, asyncio.TimeoutError):
                return fehler("GitHub ist gerade nicht erreichbar.", 502)
            return await self.update_ausfuehren(bytes(inhalt), f"GitHub, {request.remote}", True)

    # ----- Fehlerliste und Sicherung -----

    async def fehlerliste(self, request: web.Request) -> web.Response:
        return web.json_response(await asyncio.to_thread(datenbank.fehler_lesen))

    async def fehler_leeren(self, request: web.Request) -> web.Response:
        await asyncio.to_thread(datenbank.fehler_leeren)
        return web.json_response({"ok": True})

    async def sicherung_stand(self, request: web.Request) -> web.Response:
        zweiter = sicherung.zweiter_ordner()
        return web.json_response(
            {
                "letzte": sicherung.letzte_automatische(),
                "ordner": str(zweiter or ""),
                "ordner_da": bool(zweiter) and not (await laufwerke.stand()).fehlt,
            }
        )

    async def sicherung_laden(self, request: web.Request) -> web.Response:
        inhalt, problem = await asyncio.to_thread(sicherung.erstellen_soweit_moeglich)
        if problem:
            datenbank.hinweis(f"Der Verlauf fehlt in der Sicherung, er ist nicht lesbar: {problem}")
        datenbank.protokoll("aktion", f"Sicherung heruntergeladen (Weboberfläche, {request.remote})")
        name = time.strftime("overwatch-sicherung-%Y-%m-%d.zip")
        return web.Response(
            body=inhalt,
            content_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    async def sicherung_ordner(self, request: web.Request) -> web.Response:
        ordner = str((await lies_json(request)).get("ordner") or "").strip()
        if ordner:
            try:
                ordner = sauber(ordner, "Ordner", 200)
                pfad = Path(ordner)
                if not pfad.is_absolute() or not pfad.is_dir():
                    raise ValueError("Diesen Ordner gibt es auf dem Pi nicht.")
                if not os.access(pfad, os.W_OK):
                    raise ValueError("In diesen Ordner darf der Bot nicht schreiben.")
            except ValueError as f:
                return fehler(str(f), 400)
        extern = "1" if ordner and sicherung.ist_extern(Path(ordner)) else ""
        async with self.env_sperre:
            datei = konfig.ORDNER / ".env"
            bisher = sicherung.env_lesen()
            alt = {k: bisher.get(k, "") for k in ("SICHERUNG_ORDNER", "SICHERUNG_EXTERN")}
            neu = {"SICHERUNG_ORDNER": ordner, "SICHERUNG_EXTERN": extern}
            await asyncio.to_thread(env_aendern, datei, neu)
            if ordner:
                try:
                    await asyncio.to_thread(sicherung.automatisch)
                except (OSError, ValueError) as f:
                    await asyncio.to_thread(env_aendern, datei, alt)
                    return fehler(f"Die Sicherung dorthin klappt nicht: {f}", 400)
        datenbank.protokoll("aktion", f"Sicherungsordner geändert (Weboberfläche, {request.remote})")
        return web.json_response({"ok": True})

    async def sicherung_zurueck(self, request: web.Request) -> web.Response:
        problem = self.update_problem(request)
        if problem:
            return problem
        async with self.update_sperre:
            inhalt = await koerper(request, sicherung.GRENZE)
            if inhalt is None:
                return fehler("Die Datei ist zu groß.", 413)
            try:
                dateien = await asyncio.to_thread(sicherung.lesen, inhalt)
                # Ab hier gilt der neue Stand, der alte im Speicher darf ihn nicht überschreiben
                konfig.gesperrt = True
                weg = await asyncio.to_thread(sicherung.einspielen, dateien, env_aendern, sauber)
            except (ValueError, AttributeError) as f:
                konfig.gesperrt = False
                return fehler(str(f) or "Die Sicherung ist beschädigt.", 400)
            except BaseException:
                konfig.gesperrt = False
                raise
            if weg:
                namen = ", ".join(weg)
                datenbank.hinweis(f"Nicht wiederhergestellt, bitte neu eintragen: {namen}")
            datenbank.protokoll("system", f"Sicherung wiederhergestellt (Weboberfläche, {request.remote})")
            self.spaeter_beenden()
        return web.json_response({"ok": True})

    async def befehle_anmelden(self, request: web.Request) -> web.Response:
        """Meldet alle Befehle neu an, falls in Discord welche fehlen."""
        try:
            await asyncio.wait_for(kern.bot.befehle_anmelden(erzwingen=True), 40)
        except asyncio.TimeoutError:
            return fehler("Discord bremst gerade. Versuch es in einer Stunde noch einmal.", 502)
        except discord.HTTPException:
            return fehler("Discord hat das abgelehnt.", 502)
        return web.json_response({"ok": True})


# ---------- Hilfen ----------


def mittelwerte(werte: list[tuple], schritt: int) -> list[list[float]]:
    gruppen: dict[int, list[tuple]] = {}
    for zeit, *messung in werte:
        gruppen.setdefault(int(zeit // schritt), []).append(messung)
    return [
        [(nummer + 0.5) * schritt, *(round(sum(x) / len(x), 1) for x in zip(*gruppe))]
        for nummer, gruppe in sorted(gruppen.items())
    ]


def lies_adressen(eintraege) -> list[tuple[str, str]]:
    ergebnis = []
    for e in eintraege[:30]:
        name, adresse = sauber(e["name"], "Name", 40), sauber(e["adresse"], "Adresse", 200)
        if not adresse.startswith(("http://", "https://")):
            raise ValueError(f"Die Adresse von {name} muss mit http:// beginnen.")
        ergebnis.append((name, adresse))
    return ergebnis


async def laufen_lassen(*befehl: str, ordner: Path | None = None, sekunden: int = 60) -> tuple[int, str]:
    try:
        p = await asyncio.create_subprocess_exec(
            *befehl,
            cwd=ordner,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    except OSError as f:
        return 1, str(f)
    try:
        ausgabe, _ = await asyncio.wait_for(p.communicate(), sekunden)
    except asyncio.TimeoutError:
        p.kill()
        await p.wait()
        return 1, "Zeit abgelaufen"
    return p.returncode or 0, ausgabe.decode(errors="replace")[-2000:]


def update_lesen(inhalt: bytes) -> dict[str, bytes]:
    dateien = {}
    try:
        with zipfile.ZipFile(io.BytesIO(inhalt)) as z:
            for info in z.infolist():
                ordner, _, name = info.filename.rpartition("/")
                # dazu alle Programmteile, auch neue einer späteren Version
                erlaubt = name in UPDATE_DATEIEN or re.fullmatch(r"[a-z][a-z_]{0,40}\.(py|html)", name)
                # von GitHub geladene ZIPs haben noch einen Ordner mit dem Projektnamen davor
                if not re.fullmatch(r"(?:[\w.-]+/)?status-bot|", ordner) or not erlaubt:
                    continue
                if info.file_size > 2 * 1024**2:
                    raise ValueError("Eine Datei in der ZIP ist zu groß.")
                dateien[name] = z.read(info)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error):
        raise ValueError("Das ist keine lesbare ZIP-Datei.") from None
    if not UPDATE_PFLICHT <= dateien.keys():
        raise ValueError("Das ist keine vollständige Version des Bots.")
    return dateien


async def update_pruefen(dateien: dict[str, bytes]) -> None:
    """Probiert die neue Version in einem eigenen Ordner aus, bevor etwas ersetzt wird."""
    with tempfile.TemporaryDirectory() as name:
        ordner = Path(name)
        for datei, inhalt in dateien.items():
            (ordner / datei).write_bytes(inhalt)
        code, ausgabe = await laufen_lassen(
            sys.executable,
            "-m",
            "pip",
            "install",
            "-q",
            "--disable-pip-version-check",
            "-r",
            str(ordner / "requirements.txt"),
            sekunden=900,
        )
        if code:
            datenbank.hinweis(f"Update, pip: {ausgabe}")
            raise ValueError("Benötigte Pakete ließen sich nicht installieren.")
        code, ausgabe = await laufen_lassen(
            sys.executable, "-B", "-c", "import bot, web", ordner=ordner, sekunden=120
        )
        if code:
            datenbank.hinweis(f"Update, Probelauf: {ausgabe}")
            raise ValueError("Die neue Version startet nicht. Es wurde nichts geändert.")


def update_einspielen(dateien: dict[str, bytes]) -> None:
    vorher = ORDNER / "vorher"
    vorher.mkdir(exist_ok=True)
    for name in dateien:
        if (ORDNER / name).exists():
            shutil.copy2(ORDNER / name, vorher / name)
    # Startet die neue Version nicht, holt bot.py damit die vorherige zurück
    privat_schreiben(ORDNER / "update.json", json.dumps({"starts": 0, "dateien": sorted(dateien)}))
    for name, inhalt in dateien.items():
        neu = ORDNER / f"{name}.neu"
        neu.write_bytes(inhalt)
        os.replace(neu, ORDNER / name)


async def nichts() -> None:
    return None


def fehler(text: str, status: int) -> web.Response:
    return web.json_response({"fehler": text}, status=status)


async def koerper(request: web.Request, grenze: int) -> bytes | None:
    """Liest hochgeladene Daten, None wenn es zu viele sind."""
    inhalt = bytearray()
    async for stueck in request.content.iter_chunked(65536):
        inhalt += stueck
        if len(inhalt) > grenze:
            return None
    return bytes(inhalt)


async def lies_json(request: web.Request) -> dict:
    try:
        daten = await request.json()
    except ValueError:
        daten = None
    return daten if isinstance(daten, dict) else {}


def sauber(wert, name: str, laenge: int) -> str:
    text = str(wert).strip()
    if not text:
        raise ValueError(f"{name} darf nicht leer sein.")
    if len(text) > laenge:
        raise ValueError(f"{name} ist zu lang.")
    # diese Zeichen könnten in der .env weitere Zeilen oder Werte einschleusen
    if not text.isprintable() or "'" in text or "\\" in text or "${" in text:
        raise ValueError(f"{name} enthält Zeichen, die nicht erlaubt sind.")
    return text


def ganzzahl(wert, von: int, bis: int, name: str) -> int:
    try:
        zahl = int(wert)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: Bitte eine Zahl eingeben.") from None
    if not von <= zahl <= bis:
        raise ValueError(f"{name}: Erlaubt ist {von} bis {bis}.")
    return zahl


def env_aendern(datei: Path, neu: dict[str, str]) -> None:
    """Ersetzt nur die genannten Zeilen, alles andere bleibt unverändert."""
    zeilen = datei.read_text(encoding="utf-8-sig").splitlines() if datei.exists() else []
    offen = dict(neu)
    ergebnis = []
    for zeile in zeilen:
        schluessel = zeile.split("=", 1)[0].strip()
        if "=" in zeile and schluessel in neu:
            if schluessel in offen:
                ergebnis.append(f"{schluessel}='{offen.pop(schluessel)}'")
        else:
            ergebnis.append(zeile)
    ergebnis += [f"{k}='{v}'" for k, v in offen.items()]
    privat_schreiben(datei, "\n".join(ergebnis) + "\n")


# ---------- Start ----------


async def starten(port: int) -> web.AppRunner | None:
    if not PASSWORTDATEI.exists():
        print("Weboberfläche ist aus. Einschalten: Passwort festlegen mit 'python web.py'.")
        return None
    w = Web()
    app = web.Application(middlewares=[w.schutz], client_max_size=64 * 1024)
    app.add_routes(
        [
            web.get("/", w.seite),
            web.post("/api/login", w.login),
            web.post("/api/logout", w.logout),
            web.get("/api/uebersicht", w.uebersicht),
            web.get("/api/verlauf", w.verlauf),
            web.get("/api/bericht", w.bericht),
            web.get("/api/protokoll", w.protokoll),
            web.get("/api/discord", w.discord_stand),
            web.post("/api/discord/heim", w.discord_heim),
            web.post("/api/discord/funktionen", w.discord_funktionen),
            web.get("/api/sounds", w.sounds),
            web.get("/api/sounds/{id}", w.sound_datei),
            web.post("/api/sounds", w.sound_neu),
            web.post("/api/sounds/loeschen", w.sound_weg),
            web.post("/api/sounds/befehl", w.soundbefehl),
            web.post("/api/sounds/pause", w.sound_pause),
            web.post("/api/discord/warnungen", w.discord_warnungen),
            web.post("/api/discord/nachricht", w.discord_nachricht),
            web.post("/api/freigabe", w.freigabe),
            web.post("/api/geraet", w.geraet),
            web.post("/api/update", w.update),
            web.get("/api/version", w.version),
            web.post("/api/version/suchen", w.version_suchen),
            web.post("/api/version/installieren", w.version_installieren),
            web.get("/api/fehler", w.fehlerliste),
            web.post("/api/fehler/leeren", w.fehler_leeren),
            web.get("/api/sicherung", w.sicherung_stand),
            web.get("/api/sicherung/laden", w.sicherung_laden),
            web.post("/api/sicherung/ordner", w.sicherung_ordner),
            web.post("/api/sicherung/zurueck", w.sicherung_zurueck),
            web.post("/api/discord/anmelden", w.befehle_anmelden),
            web.get("/api/pi", w.pi_stand),
            web.post("/api/pi", w.pi_aktion),
            web.post("/api/aktion", w.aktion),
            web.get("/api/einstellungen", w.einstellungen),
            web.post("/api/einstellungen", w.einstellungen_speichern),
        ]
    )
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "0.0.0.0", port).start()
    except (OSError, OverflowError) as f:
        datenbank.hinweis(f"Weboberfläche startet nicht, Port {port} ist belegt oder ungültig: {f}")
        await runner.cleanup()
        return None
    print(f"Weboberfläche läuft auf Port {port}.")
    return runner


def main() -> None:
    print("Passwort für die Weboberfläche festlegen (mindestens 10 Zeichen).")
    print("Beim Tippen siehst du nichts, das ist normal.")
    while True:
        erstes = getpass.getpass("Neues Passwort: ")
        if len(erstes) < 10:
            print("Das ist zu kurz.")
        elif erstes != getpass.getpass("Noch einmal: "):
            print("Die beiden Eingaben sind verschieden.")
        else:
            break
    passwort_speichern(erstes)
    print("Gespeichert. Es gilt nach dem nächsten Start des Bots.")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nAbgebrochen.")
