"""Begrüßung, Rollen, Umfragen und Infos, auf jedem Discord-Server."""

from datetime import timedelta

import discord
from discord import app_commands

import darstellung
import datenbank
import kern
import meldungen

WILLKOMMEN = "Willkommen auf {server}, {name}! 👋"
# Rollen mit solchen Rechten vergibt der Bot nie automatisch oder per Knopf
HEIKLE_RECHTE = discord.Permissions(
    administrator=True,
    manage_guild=True,
    manage_roles=True,
    manage_channels=True,
    manage_messages=True,
    manage_webhooks=True,
    manage_expressions=True,
    manage_threads=True,
    manage_nicknames=True,
    manage_events=True,
    kick_members=True,
    ban_members=True,
    moderate_members=True,
    mention_everyone=True,
    view_audit_log=True,
    move_members=True,
    mute_members=True,
    deafen_members=True,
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


willkommen = app_commands.Group(
    name="willkommen",
    description="Begrüßung für neue Mitglieder",
    guild_only=True,
    default_permissions=discord.Permissions(manage_guild=True),
)
kern.bot.tree.add_command(willkommen)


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
    if not await meldungen.hat_recht(interaction, "manage_guild", "Server verwalten"):
        return
    rechte = kanal.permissions_for(interaction.guild.me)
    if not (rechte.view_channel and rechte.send_messages):
        await meldungen.nur_ich_sehe(interaction, f"In {kanal.mention} darf ich nicht schreiben.")
        return
    kern.bot.server_setzen(interaction.guild_id, willkommen_kanal=kanal.id, willkommen_text=text)
    vorschau = begruessung(interaction.user, kern.bot.server[str(interaction.guild_id)])["content"]
    antwort = f"Eingeschaltet in {kanal.mention}. So sieht es aus:\n{vorschau}"
    if not kern.bot.sieht_beitritte:
        antwort += "\n\n" + INTENT_HINWEIS
    await meldungen.nur_ich_sehe(interaction, antwort[:2000])


INTENT_HINWEIS = (
    "⚠️ Noch meldet mir Discord keine neuen Mitglieder. Der Besitzer des Bots muss im "
    "Developer Portal unter „Bot“ den „Server Members Intent“ einschalten und den Bot neu starten."
)


@willkommen.command(name="aus", description="Schaltet die Begrüßung aus")
async def willkommen_aus(interaction: discord.Interaction) -> None:
    if await meldungen.hat_recht(interaction, "manage_guild", "Server verwalten"):
        kern.bot.server_setzen(interaction.guild_id, willkommen_kanal=None, willkommen_text=None)
        await meldungen.nur_ich_sehe(interaction, "Die Begrüßung ist aus.")


@kern.bot.tree.command(name="autorolle", description="Diese Rolle bekommen neue Mitglieder automatisch")
@app_commands.describe(rolle="Leer lassen = ausschalten")
@app_commands.guild_only()
@app_commands.default_permissions(manage_roles=True)
async def autorolle(interaction: discord.Interaction, rolle: discord.Role | None = None) -> None:
    if not await meldungen.hat_recht(interaction, "manage_roles", "Rollen verwalten", serverweit=True):
        return
    if rolle is None:
        kern.bot.server_setzen(interaction.guild_id, autorolle=None)
        await meldungen.nur_ich_sehe(interaction, "Die Auto-Rolle ist aus.")
        return
    problem = rolle_problem(rolle)
    if not problem and not darf_rolle_vergeben(interaction.user, rolle):
        problem = "Diese Rolle steht über deiner eigenen."
    if problem:
        await meldungen.nur_ich_sehe(interaction, problem)
        return
    kern.bot.server_setzen(interaction.guild_id, autorolle=rolle.id)
    antwort = f"Neue Mitglieder bekommen ab jetzt {rolle.mention}."
    if not kern.bot.sieht_beitritte:
        antwort += "\n\n" + INTENT_HINWEIS
    await meldungen.nur_ich_sehe(interaction, antwort)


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
            await meldungen.befehl_gescheitert(interaction, "Rollenknopf", fehler)

    async def umschalten(self, interaction: discord.Interaction) -> None:
        if "rollen" in kern.bot.ausgeschaltet(interaction.guild_id or 0):
            await meldungen.nur_ich_sehe(interaction, "Die Rollenauswahl ist hier gerade ausgeschaltet.")
            return
        rolle = interaction.guild and interaction.guild.get_role(self.rolle_id)
        if not rolle:
            await meldungen.nur_ich_sehe(interaction, "Diese Rolle gibt es nicht mehr.")
            return
        # noch einmal prüfen, die Rolle kann inzwischen mehr Rechte haben
        problem = rolle_problem(rolle)
        if problem:
            await meldungen.nur_ich_sehe(interaction, problem)
            return
        try:
            if rolle in interaction.user.roles:
                await interaction.user.remove_roles(rolle, reason="Rollenauswahl")
                await meldungen.nur_ich_sehe(interaction, f"{rolle.mention} ist weg.")
            else:
                await interaction.user.add_roles(rolle, reason="Rollenauswahl")
                await meldungen.nur_ich_sehe(interaction, f"Du hast jetzt {rolle.mention}.")
        except discord.HTTPException as fehler:
            datenbank.hinweis(f"Rollenauswahl: {fehler}")
            if not interaction.response.is_done():
                await meldungen.nur_ich_sehe(interaction, "Discord hat das abgelehnt.")


@kern.bot.tree.command(
    name="rollenauswahl", description="Nachricht mit Knöpfen, über die man sich Rollen holt"
)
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
    if not await meldungen.hat_recht(interaction, "manage_roles", "Rollen verwalten", serverweit=True):
        return
    rollen = list(dict.fromkeys(x for x in (rolle1, rolle2, rolle3, rolle4, rolle5) if x))
    for rolle in rollen:
        problem = rolle_problem(rolle)
        if not problem and not darf_rolle_vergeben(interaction.user, rolle):
            problem = f"{rolle.name} steht über deiner eigenen Rolle."
        if problem:
            await meldungen.nur_ich_sehe(interaction, problem)
            return
    ansicht = discord.ui.View(timeout=None)
    for rolle in rollen:
        ansicht.add_item(RollenKnopf(rolle.id, rolle.name))
    try:
        await interaction.channel.send(
            text.replace("\\n", "\n"), view=ansicht, allowed_mentions=discord.AllowedMentions.none()
        )
    except discord.HTTPException:
        await meldungen.nur_ich_sehe(interaction, "Ich darf in diesem Kanal nicht schreiben.")
        return
    await meldungen.nur_ich_sehe(interaction, "Fertig. Zum Entfernen einfach die Nachricht löschen.")


@kern.bot.tree.command(name="umfrage", description="Startet eine Umfrage")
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
    if not await meldungen.hat_recht(interaction, "send_polls", "Umfragen erstellen"):
        return
    if not meldungen.darf_schreiben(interaction):
        await meldungen.nur_ich_sehe(interaction, "Du darfst in diesem Kanal nicht schreiben.")
        return
    poll = discord.Poll(question=frage, duration=timedelta(hours=stunden), multiple=mehrere)
    for antwort in (antwort1, antwort2, antwort3, antwort4, antwort5):
        if antwort:
            poll.add_answer(text=antwort)
    await interaction.response.send_message(poll=poll)


@kern.bot.tree.command(name="serverinfo", description="Zeigt Infos zu diesem Discord-Server")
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


@kern.bot.tree.command(name="nutzerinfo", description="Zeigt Infos zu einem Mitglied")
@app_commands.describe(mitglied="Leer lassen = du selbst")
@app_commands.guild_only()
async def nutzerinfo(interaction: discord.Interaction, mitglied: discord.Member | None = None) -> None:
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


@kern.bot.tree.command(name="hilfe", description="Zeigt, was der Bot hier kann")
@app_commands.guild_only()
async def hilfe(interaction: discord.Interaction) -> None:
    befehle = kern.bot.befehle_fuer(interaction.guild_id)
    # Nur zeigen, was die Person auch benutzen darf
    zeilen = [
        f"**/{b.name}**: {b.description}"
        for b in sorted(befehle, key=lambda b: b.name)
        if not b.default_permissions or interaction.permissions >= b.default_permissions
    ]
    anzeige = discord.Embed(
        title="Das kannst du hier benutzen",
        description=darstellung.kuerzen(zeilen, 4000),
        color=discord.Color.blurple(),
    )
    await interaction.response.send_message(embed=anzeige, ephemeral=True)
