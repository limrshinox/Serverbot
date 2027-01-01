"""Befehle für Moderation, auf jedem Discord-Server."""

import asyncio
import time
from contextlib import closing
from datetime import timedelta

import discord
from discord import app_commands

import darstellung
import datenbank
import kern
import meldungen

# Diese Systemmeldungen lassen sich bei Discord nicht löschen
NICHT_LOESCHBAR = {
    discord.MessageType.channel_name_change,
    discord.MessageType.channel_icon_change,
    discord.MessageType.thread_starter_message,
}


class LeerenBestaetigen(meldungen.Ansicht):
    def __init__(self, anzahl: int | None) -> None:
        super().__init__(timeout=60)
        self.anzahl = anzahl

    @discord.ui.button(label="Ja, löschen", style=discord.ButtonStyle.danger)
    async def ja(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        kanal = interaction.channel
        if kanal.id in kern.bot.wird_geleert:
            await interaction.response.edit_message(
                content="Dieser Kanal wird gerade schon geleert.", view=None
            )
            return
        kern.bot.wird_geleert.add(kanal.id)
        try:
            await interaction.response.edit_message(
                content="Ich lösche ... Das kann bei alten Nachrichten dauern.", view=None
            )
            live_id = kern.bot.live.get(str(kanal.id))

            def darf_weg(nachricht: discord.Message) -> bool:
                return (
                    not nachricht.pinned and nachricht.id != live_id and nachricht.type not in NICHT_LOESCHBAR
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
                datenbank.protokoll(
                    "aktion",
                    f"#{kanal} geleert: {len(weg)} Nachrichten ({interaction.guild.name}, {interaction.user.name})",
                )
            except discord.Forbidden:
                ergebnis = (
                    "Mir fehlen Rechte. Ich brauche hier „Nachrichten verwalten“ "
                    "und „Nachrichtenverlauf anzeigen“."
                )
            except discord.HTTPException as fehler:
                datenbank.hinweis(f"Leeren abgebrochen: {fehler}")
                ergebnis = "Das Löschen wurde unterbrochen. Bitte noch einmal versuchen."
        finally:
            kern.bot.wird_geleert.discard(kanal.id)
        try:
            await interaction.edit_original_response(content=ergebnis)
        except discord.HTTPException:
            print(ergebnis)  # nach 15 Minuten kann Discord die Antwort nicht mehr ändern

    @discord.ui.button(label="Abbrechen", style=discord.ButtonStyle.secondary)
    async def nein(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(content="Abgebrochen, nichts gelöscht.", view=None)


@kern.bot.tree.command(name="leeren", description="Löscht Nachrichten in diesem Kanal")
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
            "Mir fehlen Rechte. Ich brauche hier „Nachrichten verwalten“ und „Nachrichtenverlauf anzeigen“.",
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
    kanal_id = kern.bot.server.get(str(interaction.guild_id), {}).get("modlog")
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
        datenbank.hinweis(f"Mod-Protokoll auf {interaction.guild.name}: {fehler}")


def audit(interaction: discord.Interaction, grund: str | None) -> str:
    return f"{interaction.user}: {grund or 'kein Grund angegeben'}"[:512]


class ModBestaetigen(meldungen.Ansicht):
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
            datenbank.hinweis(f"{self.aktion}: {fehler}")
            await interaction.response.edit_message(content="Discord hat das abgelehnt.", view=None)
            return
        was = "gebannt" if self.aktion == "bann" else "gekickt"
        await interaction.response.edit_message(content=f"{self.ziel} wurde {was}.", view=None)
        await mod_melden(interaction, f"{self.ziel.mention} ({self.ziel}) wurde {was}", self.grund)

    @discord.ui.button(label="Abbrechen", style=discord.ButtonStyle.secondary)
    async def nein(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(content="Abgebrochen.", view=None)


@kern.bot.tree.command(name="kick", description="Wirft ein Mitglied vom Server")
@app_commands.guild_only()
@app_commands.default_permissions(kick_members=True)
async def kick(
    interaction: discord.Interaction,
    mitglied: discord.Member,
    grund: app_commands.Range[str, 1, 300] | None = None,
) -> None:
    if not await meldungen.hat_recht(interaction, "kick_members", "Mitglieder kicken"):
        return
    problem = mod_problem(interaction, mitglied, "kick_members")
    if problem:
        await meldungen.nur_ich_sehe(interaction, problem)
        return
    await meldungen.nur_ich_sehe(
        interaction,
        f"{mitglied.mention} wirklich kicken? Mit einer Einladung kann die Person zurückkommen.",
        view=ModBestaetigen(mitglied, "kick", grund),
    )


@kern.bot.tree.command(name="bann", description="Bannt ein Mitglied")
@app_commands.guild_only()
@app_commands.default_permissions(ban_members=True)
async def bann(
    interaction: discord.Interaction,
    mitglied: discord.Member,
    grund: app_commands.Range[str, 1, 300] | None = None,
) -> None:
    if not await meldungen.hat_recht(interaction, "ban_members", "Mitglieder bannen"):
        return
    problem = mod_problem(interaction, mitglied, "ban_members")
    if problem:
        await meldungen.nur_ich_sehe(interaction, problem)
        return
    await meldungen.nur_ich_sehe(
        interaction,
        f"{mitglied.mention} wirklich bannen? Die Person kann nicht zurückkommen, bis du sie "
        "mit /entbannen freigibst. Ihre Nachrichten bleiben stehen.",
        view=ModBestaetigen(mitglied, "bann", grund),
    )


@kern.bot.tree.command(name="entbannen", description="Hebt einen Bann auf")
@app_commands.describe(nutzer="Aus der Liste auswählen oder die Nutzer-ID eingeben")
@app_commands.guild_only()
@app_commands.default_permissions(ban_members=True)
async def entbannen(interaction: discord.Interaction, nutzer: str) -> None:
    if not await meldungen.hat_recht(interaction, "ban_members", "Mitglieder bannen"):
        return
    if not (nutzer.isascii() and nutzer.isdigit() and len(nutzer) <= 20):
        await meldungen.nur_ich_sehe(interaction, "Bitte jemanden aus der Liste auswählen.")
        return
    try:
        await interaction.guild.unban(discord.Object(int(nutzer)), reason=audit(interaction, None))
    except discord.NotFound:
        await meldungen.nur_ich_sehe(interaction, "Diese Person ist nicht gebannt.")
        return
    except discord.HTTPException:
        await meldungen.nur_ich_sehe(interaction, "Mir fehlt das Recht dafür.")
        return
    await meldungen.nur_ich_sehe(interaction, "Der Bann ist aufgehoben.")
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


@kern.bot.tree.command(name="timeout", description="Schaltet ein Mitglied für eine Weile stumm")
@app_commands.choices(
    dauer=[
        app_commands.Choice(name=n, value=m)
        for n, m in (
            ("5 Minuten", 5),
            ("10 Minuten", 10),
            ("1 Stunde", 60),
            ("6 Stunden", 360),
            ("1 Tag", 1440),
            ("1 Woche", 10080),
            ("Aufheben", 0),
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
    if not await meldungen.hat_recht(interaction, "moderate_members", "Mitglieder im Timeout"):
        return
    problem = mod_problem(interaction, mitglied, "moderate_members")
    if not problem and dauer.value and mitglied.guild_permissions.administrator:
        problem = "Admins kann Discord nicht stummschalten."
    if problem:
        await meldungen.nur_ich_sehe(interaction, problem)
        return
    bis = timedelta(minutes=dauer.value) if dauer.value else None
    try:
        await mitglied.timeout(bis, reason=audit(interaction, grund))
    except discord.HTTPException:
        await meldungen.nur_ich_sehe(interaction, "Discord hat das abgelehnt.")
        return
    text = f"hat Timeout: {dauer.name}" if dauer.value else "hat keinen Timeout mehr"
    await meldungen.nur_ich_sehe(interaction, f"{mitglied.mention} {text}.")
    await mod_melden(interaction, f"{mitglied.mention} {text}", grund)


def verwarnung_eintragen(server: int, nutzer: int, von: str, grund: str) -> int:
    with closing(datenbank.verlauf_db()) as db, db:
        db.execute(
            "INSERT INTO verwarnungen VALUES (?, ?, ?, ?, ?)", (time.time(), server, nutzer, von, grund)
        )
        return db.execute(
            "SELECT COUNT(*) FROM verwarnungen WHERE server = ? AND nutzer = ?", (server, nutzer)
        ).fetchone()[0]


@kern.bot.tree.command(name="verwarnen", description="Verwarnt ein Mitglied und merkt es sich")
@app_commands.guild_only()
@app_commands.default_permissions(moderate_members=True)
async def verwarnen(
    interaction: discord.Interaction,
    mitglied: discord.Member,
    grund: app_commands.Range[str, 1, 300],
) -> None:
    if not await meldungen.hat_recht(interaction, "moderate_members", "Mitglieder im Timeout"):
        return
    problem = mod_problem(interaction, mitglied, "") or (
        "Bots kann man nicht verwarnen." if mitglied.bot else None
    )
    if problem:
        await meldungen.nur_ich_sehe(interaction, problem)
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


@kern.bot.tree.command(name="verwarnungen", description="Zeigt oder löscht die Verwarnungen eines Mitglieds")
@app_commands.describe(loeschen="Alle Verwarnungen dieses Mitglieds löschen")
@app_commands.guild_only()
@app_commands.default_permissions(moderate_members=True)
async def verwarnungen(
    interaction: discord.Interaction, mitglied: discord.User, loeschen: bool = False
) -> None:
    if not await meldungen.hat_recht(interaction, "moderate_members", "Mitglieder im Timeout"):
        return
    wer = (interaction.guild_id, mitglied.id)
    if loeschen:
        if mitglied.id == interaction.user.id and mitglied.id != interaction.guild.owner_id:
            await meldungen.nur_ich_sehe(interaction, "Die eigenen Verwarnungen kannst du nicht löschen.")
            return
        with closing(datenbank.verlauf_db()) as db, db:
            anzahl = db.execute("DELETE FROM verwarnungen WHERE server = ? AND nutzer = ?", wer).rowcount
        await meldungen.nur_ich_sehe(interaction, f"{anzahl} Verwarnungen von {mitglied.mention} gelöscht.")
        if anzahl:
            await mod_melden(interaction, f"Verwarnungen von {mitglied.mention} gelöscht", None)
        return
    with closing(datenbank.verlauf_db()) as db:
        liste = db.execute(
            "SELECT zeit, von, grund FROM verwarnungen WHERE server = ? AND nutzer = ? ORDER BY zeit DESC",
            wer,
        ).fetchall()
    zeilen = [f"<t:{int(zeit)}:d> von {von}: {grund}" for zeit, von, grund in liste]
    anzeige = discord.Embed(
        title=f"Verwarnungen von {mitglied}"[:256],
        description=darstellung.kuerzen(zeilen, 4000) or "Keine.",
        color=discord.Color.orange() if zeilen else discord.Color.green(),
    )
    await interaction.response.send_message(embed=anzeige, ephemeral=True)


@kern.bot.tree.command(
    name="modlog", description="Kanal, in dem Kicks, Banns und Verwarnungen protokolliert werden"
)
@app_commands.describe(kanal="Leer lassen = ausschalten")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
async def modlog(interaction: discord.Interaction, kanal: discord.TextChannel | None = None) -> None:
    if not await meldungen.hat_recht(interaction, "manage_guild", "Server verwalten"):
        return
    if kanal:
        rechte = kanal.permissions_for(interaction.guild.me)
        if not (rechte.view_channel and rechte.send_messages and rechte.embed_links):
            await meldungen.nur_ich_sehe(interaction, f"In {kanal.mention} darf ich nicht schreiben.")
            return
    kern.bot.server_setzen(interaction.guild_id, modlog=kanal.id if kanal else None)
    await meldungen.nur_ich_sehe(
        interaction,
        f"Moderation wird in {kanal.mention} protokolliert. Der Kanal sollte nur für das Team sichtbar sein."
        if kanal
        else "Das Mod-Protokoll ist aus.",
    )


@kern.bot.tree.command(name="langsam", description="Legt fest, wie oft man in diesem Kanal schreiben darf")
@app_commands.describe(sekunden="Wartezeit zwischen zwei Nachrichten, 0 = aus")
@app_commands.guild_only()
@app_commands.default_permissions(manage_channels=True)
async def langsam(interaction: discord.Interaction, sekunden: app_commands.Range[int, 0, 21600]) -> None:
    if not await meldungen.hat_recht(interaction, "manage_channels", "Kanäle verwalten"):
        return
    try:
        await interaction.channel.edit(slowmode_delay=sekunden, reason=audit(interaction, None))
    except discord.HTTPException:
        await meldungen.nur_ich_sehe(interaction, "Mir fehlt das Recht „Kanäle verwalten“.")
        return
    await meldungen.nur_ich_sehe(
        interaction,
        f"Hier geht jetzt eine Nachricht alle {sekunden} Sekunden."
        if sekunden
        else "Der Langsam-Modus ist aus.",
    )
