"""Der Bot selbst: Verbindung, Aufgaben im Hintergrund und welche Befehle es wo gibt."""

import asyncio
import hashlib
import json
import sqlite3
import sys
import time
import traceback
from datetime import datetime

import aiohttp
import discord
from discord import app_commands
from discord.ext import tasks

import darstellung
import datenbank
import konfig
import meldungen
import pve
import raspberry
import sicherung
import ueberwachung
import versionen

# Diese Bereiche gibt es auf jedem Discord-Server, in der Weboberfläche einzeln abschaltbar.
# Alles andere ist Homelab und bleibt auf dem Heimserver, auch künftige Befehle.
BEREICHE = {
    "moderation": (
        "Moderation",
        {"verwarnen", "verwarnungen", "timeout", "kick", "bann", "entbannen", "modlog", "leeren", "langsam"},
    ),
    "begruessung": ("Begrüßung und Auto-Rolle", {"willkommen", "autorolle"}),
    "rollen": ("Rollen per Knopf", {"rollenauswahl"}),
    "nuetzliches": ("Umfragen und Infos", {"umfrage", "serverinfo", "nutzerinfo"}),
    "sounds": ("Sounds", set()),  # die Namen stehen in den Sound-Einstellungen
}
UEBERALL = {"hilfe"}.union(*(namen for _, namen in BEREICHE.values()))


class Befehlsbaum(app_commands.CommandTree):
    """Zweite Sperre, falls Discord einen Befehl noch zeigt, den es dort nicht mehr gibt."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        name = (interaction.data or {}).get("name")
        if interaction.guild_id and self.client.hat_befehl(interaction.guild_id, name):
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
        await meldungen.befehl_gescheitert(interaction, f"/{name}", error)


class StatusBot(discord.Client):
    def __init__(self) -> None:
        super().__init__(
            intents=discord.Intents(guilds=True),
            allowed_mentions=discord.AllowedMentions(everyone=False),
        )
        self.tree = Befehlsbaum(self)
        self.heim_id: int | None = None
        self.heim_befehle: list = []
        self.allgemeine_befehle: list = []
        self.server: dict[str, dict] = {}  # Server-ID -> Einstellungen
        self.sieht_beitritte = False
        self.live: dict[str, int] = {}  # Kanal-ID -> Nachrichten-ID
        self.wird_geleert: set[int] = set()  # Kanäle, die gerade geleert werden
        self.warn = ueberwachung.Warnungen()
        self.besitzer_id: int | None = None  # nur diese Person darf neu starten
        self.gemeldet = False
        self.bericht_ab = 0.0  # nach einem Fehler erst später wieder versuchen
        self.hintergrund: set[asyncio.Task] = set()
        self.neue_version: dict | None = None
        self.pi_stand = raspberry.pi_ergebnis().get("zeit")
        self.web = None  # läuft nur, wenn ein Passwort festgelegt ist
        self.http_session: aiohttp.ClientSession | None = None

    async def setup_hook(self) -> None:
        self.http_session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8))
        if konfig.MERKDATEI.exists():
            try:
                self.live = dict(json.loads(konfig.MERKDATEI.read_text(encoding="utf-8")))
            except (ValueError, TypeError):
                datenbank.hinweis("live.json ist beschädigt und wird neu angelegt.")
        app = await self.application_info()
        self.besitzer_id = app.team.owner_id if app.team else app.owner.id
        # Beitritte meldet Discord nur, wenn "Server Members Intent" im Developer Portal an
        # ist. Fordert der Bot das an, obwohl es aus ist, darf er sich nicht verbinden.
        self.sieht_beitritte = bool(
            app.flags.gateway_guild_members or app.flags.gateway_guild_members_limited
        )
        self._connection._intents.members = self.sieht_beitritte
        self.add_dynamic_items(gemeinschaft.RollenKnopf)
        try:
            self.server = dict(json.loads(konfig.SERVERDATEI.read_text(encoding="utf-8")))
        except FileNotFoundError:
            pass
        except (ValueError, TypeError):
            datenbank.hinweis("server.json ist beschädigt. Begrüßung und Auto-Rolle bitte neu einstellen.")
        if konfig.PVE_URL:  # ohne Proxmox gibt es nichts neu zu starten
            for befehl in homelab.proxmox_befehle():
                self.tree.add_command(befehl)
        self.warn.laden()
        self.aufzeichnen.start()
        self.pi_updates_melden.start()
        self.version_melden.start()
        self.nachts_sichern.start()
        if konfig.WAECHTER_URL:
            self.lebenszeichen.start()
        self.web = await web.starten(konfig.WEB_PORT)
        try:
            self.heim_id = int(json.loads(konfig.HEIMDATEI.read_text(encoding="utf-8"))["id"])
        except (OSError, ValueError, KeyError, TypeError):
            pass  # wird in on_ready bestimmt
        # Jeder Server bekommt nur seine Befehle, für alle gemeinsam wird nichts angemeldet
        for befehl in self.tree.get_commands():
            self.tree.remove_command(befehl.name)
            liste = self.allgemeine_befehle if befehl.name in UEBERALL else self.heim_befehle
            liste.append(befehl)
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
        konfig.schreiben(konfig.MERKDATEI, self.live)

    async def on_ready(self) -> None:
        if not self.gemeldet:  # on_ready kommt nach jeder neuen Verbindung
            self.gemeldet = True
            datenbank.protokoll("system", "Bot gestartet")
            # vor dem Anmelden der Befehle, denn dabei kann Discord lange bremsen
            aufgabe = asyncio.create_task(versionen.update_bestaetigen())
            self.hintergrund.add(aufgabe)
            aufgabe.add_done_callback(self.hintergrund.discard)
            if self.heim_id is None:
                vorschlag = self.heim_vermuten()
                if vorschlag:
                    self.heim_merken(vorschlag)
                else:
                    print("Heimserver bitte in der Weboberfläche unter Discord auswählen.")
            try:
                await self.befehle_anmelden()
            except discord.HTTPException:
                pass  # steht schon in der Fehlerliste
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
        datenbank.protokoll("system", f"Bot ist jetzt auf dem Discord-Server {server.name}")
        if self.heim_id is None and len(self.guilds) == 1:
            self.heim_merken(server.id)
        self.befehle_eintragen(server.id)
        try:  # nach einem Rauswurf sind die Befehle dort weg, deshalb immer neu anmelden
            await anmelden(discord.Object(server.id), erzwingen=True)
        except discord.HTTPException as fehler:
            datenbank.hinweis(f"Befehle auf {server.name} nicht angemeldet: {fehler}")

    # ----- Einstellungen je Server und Beitritte -----

    def server_setzen(self, server_id: int, **werte) -> None:
        """Speichert Einstellungen. None löscht einen Eintrag."""
        eintrag = self.server.setdefault(str(server_id), {})
        for name, wert in werte.items():
            if wert is None:
                eintrag.pop(name, None)
            else:
                eintrag[name] = wert
        konfig.schreiben(konfig.SERVERDATEI, self.server)

    async def on_member_join(self, mitglied: discord.Member) -> None:
        if mitglied.bot or "begruessung" in self.ausgeschaltet(mitglied.guild.id):
            return
        werte = self.server.get(str(mitglied.guild.id), {})
        rolle = mitglied.guild.get_role(werte.get("autorolle") or 0)
        if rolle and gemeinschaft.rolle_problem(rolle) is None:
            try:
                await mitglied.add_roles(rolle, reason="Auto-Rolle")
            except discord.HTTPException as fehler:
                datenbank.hinweis(f"Auto-Rolle auf {mitglied.guild.name}: {fehler}")
        kanal = mitglied.guild.get_channel(werte.get("willkommen_kanal") or 0)
        if kanal:
            try:
                await kanal.send(**gemeinschaft.begruessung(mitglied, werte))
            except discord.HTTPException as fehler:
                datenbank.hinweis(f"Begrüßung auf {mitglied.guild.name}: {fehler}")

    async def on_error(self, event: str, *args, **kwargs) -> None:
        fehler = sys.exc_info()[1]
        datenbank.hinweis(f"{event}: {type(fehler).__name__}: {fehler}", traceback.format_exc())

    async def on_guild_remove(self, server: discord.Guild) -> None:
        datenbank.protokoll("system", f"Bot ist nicht mehr auf dem Discord-Server {server.name}")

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
        konfig.schreiben(konfig.HEIMDATEI, {"id": server_id})

    def ist_daheim(self, kanal_id: int) -> bool:
        """Ob Homelab-Daten in diesen Kanal dürfen."""
        kanal = self.get_channel(kanal_id)
        # Threads kennt der Bot nicht immer. Sie können nur vom Heimserver stammen,
        # weil es /live und /warnungen woanders nicht gibt.
        return self.heim_id is not None and (kanal is None or kanal.guild.id == self.heim_id)

    def ausgeschaltet(self, server_id: int) -> set[str]:
        return set(self.server.get(str(server_id), {}).get("aus", []))

    def hat_befehl(self, server_id: int, name: str) -> bool:
        aus = self.ausgeschaltet(server_id)
        for bereich, (_, namen) in BEREICHE.items():
            if name in namen or (
                bereich == "sounds" and name in soundbefehle.sound_einstellungen()["befehle"]
            ):
                return bereich not in aus
        return name in UEBERALL or (self.heim_id is not None and server_id == self.heim_id)

    def befehle_fuer(self, server_id: int) -> list:
        liste = [b for b in self.allgemeine_befehle if self.hat_befehl(server_id, b.name)]
        if "sounds" not in self.ausgeschaltet(server_id):
            liste += [
                soundbefehle.sound_befehl(name) for name in soundbefehle.sound_einstellungen()["befehle"]
            ]
        return liste + (self.heim_befehle if server_id == self.heim_id else [])

    def befehle_eintragen(self, server_id: int) -> None:
        ort = discord.Object(server_id)
        self.tree.clear_commands(guild=ort)
        for befehl in self.befehle_fuer(server_id):
            self.tree.add_command(befehl, guild=ort)

    async def befehle_anmelden(self, erzwingen: bool = False) -> None:
        # erst alle eintragen, damit sie gehen, auch wenn Discord beim Anmelden bremst
        for server in self.guilds:
            self.befehle_eintragen(server.id)
        problem = None
        for server in self.guilds:
            try:
                await anmelden(discord.Object(server.id), erzwingen)
            except discord.Forbidden:
                datenbank.hinweis(
                    f"Auf {server.name} darf ich keine Befehle anmelden. Lade mich dort neu ein."
                )
            except discord.HTTPException as fehler:
                datenbank.hinweis(f"Befehle auf {server.name} nicht angemeldet: {fehler}")
                problem = fehler
        await anmelden(None, erzwingen)  # entfernt die gemeinsamen Befehle älterer Versionen
        if problem:
            raise problem

    async def heim_setzen(self, server_id: int) -> None:
        self.heim_merken(server_id)

        def bleibt(kanal_id: int) -> bool:
            # Unbekannte Kanäle können Threads des bisherigen Servers sein, also auch weg damit
            kanal = self.get_channel(kanal_id)
            return kanal is not None and kanal.guild.id == server_id

        # Anzeigen und Warnungen vom bisherigen Server dort nicht weiterführen
        self.live = {k: n for k, n in self.live.items() if bleibt(int(k))}
        self.speichern()
        if self.warn.kanal and not bleibt(self.warn.kanal):
            homelab.warnungen_ausschalten("Heimserver gewechselt")
        await self.befehle_anmelden()

    @tasks.loop(minutes=1)
    async def aktualisieren(self) -> None:
        if not self.live:
            return
        try:
            anzeige = await darstellung.baue_anzeige(self.http_session)
        except Exception as fehler:  # sonst bliebe die Anzeige bis zum nächsten Neustart stehen
            datenbank.hinweis(f"Live-Anzeige: {type(fehler).__name__}: {fehler}")
            return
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
                datenbank.hinweis(f"Live-Anzeige nicht aktualisiert: {fehler}")

    @tasks.loop(minutes=1)
    async def lebenszeichen(self) -> None:
        # Bleibt das aus, schlägt healthchecks.io von außen Alarm
        try:
            async with self.http_session.get(konfig.WAECHTER_URL) as antwort:
                antwort.raise_for_status()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as fehler:
            datenbank.hinweis(f"Lebenszeichen nicht gesendet: {type(fehler).__name__}")

    @tasks.loop(minutes=1)
    async def aufzeichnen(self) -> None:
        grad = pve.eigene_temperatur()
        if grad is not None:
            try:
                await asyncio.to_thread(datenbank.temperatur_speichern, grad)
            except sqlite3.Error as fehler:
                datenbank.hinweis(f"Temperatur nicht gespeichert: {fehler}")
        try:
            s = await pve.hole_status(self.http_session)
            await asyncio.to_thread(datenbank.verlauf_speichern, s)
        except Exception as fehler:  # ein fehlender Messwert ist eine Lücke im Diagramm
            datenbank.hinweis(f"Kein Messwert: {type(fehler).__name__}: {fehler}")

    @tasks.loop(minutes=30)
    async def pi_updates_melden(self) -> None:
        try:
            jetzt = datetime.now()
            # nicht nachts, sondern ab der Uhrzeit des Morgenberichts
            if (
                not self.warn.kanal
                or not self.ist_daheim(self.warn.kanal)
                or jetzt.hour < konfig.BERICHT_STUNDE
            ):
                return
            pakete = await raspberry.pi_pakete()
            sicherheit = sorted(f"{p.name} {p.neu}" for p in pakete if p.sicherheit)
            neu = [p for p in sicherheit if p not in self.warn.pi_sicherheit]
            woche_um = self.warn.pi_gemeldet < time.time() - 7 * 86400
            # Sicherheitsupdates sofort, alles andere höchstens einmal pro Woche
            if not pakete or not (neu or woche_um):
                return
            text = f"🔄 Für den Raspberry Pi gibt es {raspberry.anzahl_updates(pakete)}."
            text += " Installieren kannst du sie in der Weboberfläche unter Einstellungen."
            await self.get_partial_messageable(self.warn.kanal).send(text)
            self.warn.pi_gemeldet = time.time()
            self.warn.pi_sicherheit = sicherheit
            self.warn.speichern()
        except Exception as fehler:  # beim nächsten Mal wieder versuchen
            datenbank.hinweis(f"Pi-Updates: {type(fehler).__name__}: {fehler}")

    @tasks.loop(hours=6)
    async def version_melden(self) -> None:
        try:
            neu = await versionen.neue_version_suchen()
            if not neu or neu["version"] == self.warn.version_gemeldet:
                return
            if not self.warn.kanal or not self.ist_daheim(self.warn.kanal):
                return
            zeilen = "".join(f"\n- {n}" for n in neu["neu"])[:1700]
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
            datenbank.hinweis(f"Versionssuche: {type(fehler).__name__}: {fehler}")

    @tasks.loop(minutes=20)
    async def nachts_sichern(self) -> None:
        try:
            if not sicherung.faellig(datetime.now()):
                return
            problem = ""
            try:
                await asyncio.to_thread(sicherung.automatisch)
            except sicherung.StickFehlt as fehler:
                datenbank.hinweis(f"Nächtliche Sicherung: {fehler}")
            except Exception as fehler:
                problem = f"Bei der nächtlichen Sicherung gab es ein Problem. {fehler}"
                datenbank.hinweis(f"Nächtliche Sicherung: {type(fehler).__name__}: {fehler}")
            self.warn.melde(
                "sicherung", bool(problem), problem, "Die nächtliche Sicherung klappt wieder.", minuten=1
            )
        except Exception as fehler:
            datenbank.hinweis(f"Nächtliche Sicherung: {type(fehler).__name__}: {fehler}")

    def pi_ergebnis_protokollieren(self) -> None:
        ergebnis = raspberry.pi_ergebnis()
        if ergebnis.get("zeit") == self.pi_stand:
            return
        self.pi_stand = ergebnis.get("zeit")
        if ergebnis.get("aktion") == "installieren":
            if ergebnis.get("ok"):
                datenbank.protokoll("gut", "Pi-Updates installiert")
            else:
                datenbank.protokoll("warnung", "Pi-Updates sind fehlgeschlagen")

    @tasks.loop(minutes=1)
    async def ueberwachen(self) -> None:
        try:
            self.pi_ergebnis_protokollieren()
            # läuft auch ohne Warnkanal, damit das Protokoll vollständig ist
            await ueberwachung.pruefe_werte(self.http_session, self.warn)
            if not self.warn.kanal or not self.ist_daheim(self.warn.kanal):
                self.warn.offen.clear()
                return
            await self.warnungen_senden()
            if (
                konfig.PVE_URL
                and self.warn.bericht_faellig(datetime.now())
                and time.monotonic() >= self.bericht_ab
            ):
                self.bericht_ab = time.monotonic() + 1800
                await self.morgenbericht()
                self.bericht_ab = 0.0
        except Exception as fehler:  # die Überwachung darf nie ganz stehen bleiben
            datenbank.hinweis(f"Überwachung: {type(fehler).__name__}: {fehler}")

    async def morgenbericht(self) -> None:
        anzeige, befunde = await ueberwachung.baue_bericht(self.http_session, self.warn.letzter_bericht)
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
            datenbank.hinweis("Ich darf im Warnkanal nicht schreiben. Bitte /warnungen neu einstellen.")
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
        bekannt = json.loads(konfig.BEFEHLSDATEI.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        bekannt = {}
    if bekannt.get(wo) == stand and not erzwingen:
        return False
    await bot.tree.sync(guild=ort)
    bekannt[wo] = stand
    konfig.schreiben(konfig.BEFEHLSDATEI, bekannt)
    return True


async def anmelden_mit_frist(sekunden: int = 15) -> bool:
    """Falsch, wenn Discord gerade bremst. Das Anmelden läuft dann im Hintergrund weiter."""
    aufgabe = asyncio.create_task(bot.befehle_anmelden())
    try:
        await asyncio.wait_for(asyncio.shield(aufgabe), sekunden)
        return True
    except asyncio.TimeoutError:
        bot.hintergrund.add(aufgabe)

        def fertig(t: asyncio.Task) -> None:
            bot.hintergrund.discard(t)
            if not t.cancelled() and t.exception():
                datenbank.hinweis(f"Befehle verspätet nicht angemeldet: {t.exception()}")

        aufgabe.add_done_callback(fertig)
        return False


# Diese Module melden beim Laden ihre Befehle am Bot an, deshalb erst hier
import gemeinschaft  # noqa: E402
import homelab  # noqa: E402
import moderation  # noqa: E402
import soundbefehle  # noqa: E402
import web  # noqa: E402
