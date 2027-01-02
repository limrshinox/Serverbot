"""Befehle, die es nur auf dem Heimserver gibt."""

import asyncio
import time

import aiohttp
import discord
from discord import app_commands

import darstellung
import datenbank
import kern
import konfig
import meldungen
import pve
import ueberwachung


@kern.bot.tree.command(name="status", description="Zeigt Laufzeit und Auslastung des Servers")
@app_commands.guild_only()
async def status(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    await interaction.followup.send(embed=await darstellung.baue_anzeige(kern.bot.http_session))


@kern.bot.tree.command(name="live", description="Status-Anzeige in diesem Kanal, jede Minute aktualisiert")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def live(interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True)
    anzeige = await darstellung.baue_anzeige(kern.bot.http_session)
    try:
        nachricht = await interaction.channel.send(embed=anzeige)
    except discord.Forbidden:
        await interaction.followup.send("Ich darf in diesem Kanal nicht schreiben.")
        return
    kern.bot.live[str(interaction.channel_id)] = nachricht.id
    kern.bot.speichern()
    await interaction.followup.send("Fertig. Zum Beenden einfach die Status-Nachricht löschen.")


@kern.bot.tree.command(name="verlauf", description="Diagramm der Auslastung")
@app_commands.describe(zeitraum="Ohne Angabe: die letzten 24 Stunden")
@app_commands.choices(
    zeitraum=[
        app_commands.Choice(name="24 Stunden", value=1),
        app_commands.Choice(name="7 Tage", value=7),
    ]
)
@app_commands.guild_only()
async def verlauf(interaction: discord.Interaction, zeitraum: app_commands.Choice[int] | None = None) -> None:
    await interaction.response.defer()
    tage = zeitraum.value if zeitraum else 1
    daten = await asyncio.to_thread(datenbank.verlauf_lesen, tage * 86400)
    if len(daten) < 2:
        await interaction.followup.send(
            "Ich habe noch keine Messwerte. Versuch es in ein paar Minuten noch einmal."
        )
        return
    try:
        bild = await asyncio.to_thread(darstellung.male_verlauf, daten, tage)
    except ImportError:
        await interaction.followup.send(
            "Mir fehlt matplotlib. Bitte die neue requirements.txt in den Ordner legen "
            "und start.bat neu starten."
        )
        return
    titel = "letzte 24 Stunden" if tage == 1 else "letzte 7 Tage"
    anzeige = discord.Embed(title=f"📈 {konfig.SERVER_NAME}, {titel}", color=discord.Color.blurple())
    anzeige.set_image(url="attachment://verlauf.png")
    await interaction.followup.send(embed=anzeige, file=discord.File(bild, filename="verlauf.png"))


def warnungen_ausschalten(wer: str) -> None:
    kern.bot.warn.kanal = None
    kern.bot.warn.offen.clear()
    kern.bot.warn.aktiv.clear()
    kern.bot.warn.zaehler.clear()
    kern.bot.warn.speichern()
    datenbank.protokoll("aktion", f"Warnungen ausgeschaltet ({wer})")


async def warnungen_einschalten(kanal, wer: str) -> None:
    text = (
        f"🔔 Warnungen für **{konfig.SERVER_NAME}** kommen ab jetzt hierher: "
        f"Speicherplatz ab {konfig.WARN_PLATTE} %, Arbeitsspeicher ab {konfig.WARN_RAM} %"
    )
    if konfig.DIENSTE:
        text += ", Ausfall von " + ", ".join(name for name, _ in konfig.DIENSTE)
    if konfig.PVE_URL:
        text += f". Um {konfig.BERICHT_STUNDE} Uhr kommt der Bericht zu Backups, Festplatten und Updates"
        if not kanal.permissions_for(kanal.guild.me).embed_links:
            text += ". ⚠️ Dafür fehlt mir hier noch das Recht „Links einbetten“"
    await kanal.send((text + ".")[:1900])
    if not kern.bot.warn.kanal:
        kern.bot.warn.letzter_bericht = time.time()  # erster Bericht erst am nächsten Morgen
        # schon bestehende Probleme im neuen Kanal noch einmal melden
        kern.bot.warn.aktiv.clear()
        kern.bot.warn.zaehler.clear()
    kern.bot.warn.kanal = kanal.id
    kern.bot.warn.speichern()
    datenbank.protokoll("aktion", f"Warnungen eingeschaltet in #{kanal} ({wer})")


@kern.bot.tree.command(name="warnungen", description="Warnungen in diesem Kanal ein- oder ausschalten")
@app_commands.describe(schalter="An: Warnungen kommen in diesen Kanal")
@app_commands.choices(
    schalter=[
        app_commands.Choice(name="an", value="an"),
        app_commands.Choice(name="aus", value="aus"),
    ]
)
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def warnungen(interaction: discord.Interaction, schalter: app_commands.Choice[str]) -> None:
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


async def nur_besitzer(interaction: discord.Interaction) -> bool:
    if kern.bot.besitzer_id is not None and interaction.user.id == kern.bot.besitzer_id:
        return True
    await interaction.response.send_message("Das darf nur der Besitzer des Bots.", ephemeral=True)
    return False


async def schalte(gast: pve.Gast | None, aktion: str) -> str:
    """Führt neustart, start oder stop aus. gast=None ist der ganze Server."""
    if gast is None:
        await pve.proxmox(kern.bot.http_session, "POST", "status", command="reboot")
        return f"🔄 **{konfig.SERVER_NAME}** startet neu. Das dauert ein paar Minuten."
    # timeout: so lange darf das saubere Herunterfahren dauern
    befehl, daten = {
        "neustart": ("reboot", {"timeout": "180"}),
        "start": ("start", {}),
        "stop": ("shutdown", {"timeout": "180"}),
    }[aktion]
    aufgabe = await pve.proxmox(kern.bot.http_session, "POST", f"{gast.pfad}/status/{befehl}", **daten)
    ende = await pve.warte_auf_aufgabe(kern.bot.http_session, aufgabe)
    if ende is None:
        return f"⚠️ **{gast.name}** braucht ungewöhnlich lange. Schau in Proxmox nach."
    if ende == "OK" or ende.startswith("WARNINGS"):
        if aktion == "stop":
            return f"🔴 **{gast.name}** ist jetzt aus."
        return f"🟢 **{gast.name}** läuft."
    return f"❌ **{gast.name}**: Proxmox meldet einen Fehler: {ende[:300]}"


class Bestaetigen(meldungen.Ansicht):
    """Rückfrage vor einer Aktion. gast=None steht für den ganzen Server."""

    def __init__(self, gast: pve.Gast | None, aktion: str) -> None:
        super().__init__(timeout=60)
        self.gast = gast
        self.aktion = aktion  # neustart, start oder stop

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await nur_besitzer(interaction)

    @discord.ui.button(label="Ja, ausführen", style=discord.ButtonStyle.danger)
    async def ja(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        name = self.gast.name if self.gast else konfig.SERVER_NAME
        text = f"⏳ **{name}**: Befehl wird ausgeführt ..."
        if self.gast is None or pve.ist_eigener_container(self.gast):
            text += "\nLaufe ich selbst darauf, bin ich gleich kurz offline."
        await interaction.response.edit_message(content=text, view=None)
        print(f"{self.aktion}: {name}, ausgelöst von {interaction.user}")
        was = {"neustart": "Neustart", "start": "Einschalten", "stop": "Ausschalten"}[self.aktion]
        datenbank.protokoll("aktion", f"{was} von {name} (Discord, {interaction.user.name})")
        try:
            ergebnis = await schalte(self.gast, self.aktion)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as fehler:
            ergebnis = pve.erklaere_fehler(fehler)
        try:
            await interaction.edit_original_response(content=ergebnis)
        except discord.HTTPException:
            print(ergebnis)

    @discord.ui.button(label="Abbrechen", style=discord.ButtonStyle.secondary)
    async def nein(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(content="Abgebrochen.", view=None)


async def finde_gast(interaction: discord.Interaction, eingabe: str) -> pve.Gast | None:
    """Prüft den Besitzer und sucht den Container. Bei None ist schon geantwortet."""
    if not await nur_besitzer(interaction):
        return None
    await interaction.response.defer(ephemeral=True)
    try:
        gaeste = await pve.hole_gaeste(kern.bot.http_session)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as fehler:
        await interaction.followup.send(pve.erklaere_fehler(fehler), ephemeral=True)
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
    if kern.bot.besitzer_id is None or interaction.user.id != kern.bot.besitzer_id:
        return []
    try:
        gaeste = await asyncio.wait_for(pve.hole_gaeste(kern.bot.http_session), 2.5)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return []
    return [
        app_commands.Choice(name=f"{'🟢' if g.laeuft else '🔴'} {g.name} ({g.nummer})"[:100], value=g.pfad)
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
    if pve.ist_eigener_container(gast):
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
        f"Wirklich den **ganzen Server** {konfig.SERVER_NAME} neu starten? "
        "Alle Container und VMs gehen dabei kurz offline.",
        view=Bestaetigen(None, "neustart"),
        ephemeral=True,
    )


async def starte_backup(gast: pve.Gast, speicher: str) -> str:
    return await pve.proxmox(
        kern.bot.http_session,
        "POST",
        "vzdump",
        vmid=str(gast.nummer),
        storage=speicher,
        mode="snapshot",
        compress="zstd",
        remove="0",  # alte Backups nie löschen
        **{"notes-template": "{{guestname}}, über Overwatch"},
    )


async def warte_auf_backup(gast: pve.Gast, aufgabe: str) -> str:
    ende = await pve.warte_auf_aufgabe(kern.bot.http_session, aufgabe, 12 * 3600, 10)
    if ende is None:
        return f"⚠️ Das Backup von **{gast.name}** läuft seit 12 Stunden. Schau in Proxmox nach."
    if ende == "OK":
        return f"✅ Backup von **{gast.name}** ist fertig."
    if ende.startswith("WARNINGS"):
        return f"⚠️ Backup von **{gast.name}** ist fertig, aber mit Warnungen. Schau in Proxmox nach."
    return f"❌ Backup von **{gast.name}** ist fehlgeschlagen: {ende[:300]}"


class BackupBestaetigen(meldungen.Ansicht):
    def __init__(self, gast: pve.Gast, speicher: str) -> None:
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
            datenbank.protokoll("aktion", f"Backup von {self.gast.name} (Discord, {interaction.user.name})")
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as fehler:
            await interaction.edit_original_response(content=pve.erklaere_fehler(fehler))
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
        ziel = await pve.backup_ziel(kern.bot.http_session)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as fehler:
        await interaction.followup.send(pve.erklaere_fehler(fehler), ephemeral=True)
        return
    if ziel is None:
        await interaction.followup.send(
            "Ich finde in Proxmox keinen Speicher für Backups, siehe ANLEITUNG.md.",
            ephemeral=True,
        )
        return
    frei = (ziel.get("avail") or 0) / 1024**3
    await interaction.followup.send(
        f"**{gast.name}** ({gast.nummer}) jetzt sichern?\nZiel: {ziel['storage']}, {frei:.0f} GB frei",
        view=BackupBestaetigen(gast, ziel["storage"]),
        ephemeral=True,
    )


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


@app_commands.command(name="updates", description="Zeigt verfügbare Updates für Proxmox")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def updates(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    try:
        zeilen, _ = await ueberwachung.pruefe_updates(kern.bot.http_session)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as fehler:
        await interaction.followup.send(pve.erklaere_fehler(fehler))
        return
    anzeige = discord.Embed(
        title=f"Updates für {konfig.SERVER_NAME}",
        description=darstellung.kuerzen(zeilen, 2000),
        color=discord.Color.blurple(),
    )
    await interaction.followup.send(embed=anzeige)


@app_commands.command(name="container", description="Zeigt alle Container und VMs mit Auslastung")
@app_commands.guild_only()
async def container_uebersicht(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    try:
        gaeste = await pve.hole_gaeste(kern.bot.http_session)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as fehler:
        await interaction.followup.send(pve.erklaere_fehler(fehler))
        return
    gb = 1024**3
    zeilen = []
    for g in gaeste:
        if g.laeuft:
            ram = f"{g.ram_belegt / gb:.1f} von {g.ram_gesamt / gb:.1f} GB".replace(".", ",")
            zeilen.append(
                f"🟢 **{g.name}** ({g.nummer}), seit {darstellung.text_laufzeit(g.laufzeit)}\n"
                f"Prozessor {g.cpu:.0f} %, Arbeitsspeicher {ram}"
            )
        else:
            zeilen.append(f"🔴 **{g.name}** ({g.nummer}), aus")
    anzeige = discord.Embed(
        title=f"Container auf {konfig.SERVER_NAME}",
        description=darstellung.kuerzen(zeilen, 4000) or "Keine Container gefunden.",
        color=discord.Color.blurple(),
    )
    await interaction.followup.send(embed=anzeige)


@app_commands.command(name="bericht", description="Prüft jetzt Backups, Festplatten und Updates")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def bericht(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    anzeige, _ = await ueberwachung.baue_bericht(kern.bot.http_session, time.time() - 86400)
    await interaction.followup.send(embed=anzeige)
