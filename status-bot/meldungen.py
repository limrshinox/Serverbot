"""Antworten in Discord: Fehler, Hinweise und die Prüfung von Rechten."""

import traceback

import discord

import datenbank


async def befehl_gescheitert(interaction: discord.Interaction, wo: str, fehler: Exception) -> None:
    """Antwortet verständlich, statt Discord „Anwendung reagiert nicht“ zeigen zu lassen."""
    fehler = getattr(fehler, "original", fehler)
    datenbank.hinweis(f"{wo}: {type(fehler).__name__}: {fehler}", "".join(traceback.format_exception(fehler)))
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


async def nur_ich_sehe(interaction: discord.Interaction, text: str, **mehr) -> None:
    await interaction.response.send_message(text, ephemeral=True, **mehr)


def darf_schreiben(interaction: discord.Interaction) -> bool:
    """Ob die Person hier selbst schreiben darf. In Threads gilt dafür ein eigenes Recht."""
    if isinstance(interaction.channel, discord.Thread):
        return interaction.permissions.send_messages_in_threads
    return interaction.permissions.send_messages


async def hat_recht(
    interaction: discord.Interaction, recht: str, name: str, serverweit: bool = False
) -> bool:
    """Prüft das Recht noch einmal selbst, falls es in den Servereinstellungen verstellt ist.

    serverweit: Ein Recht, das nur in diesem Kanal gilt, reicht nicht.
    """
    rechte = interaction.user.guild_permissions if serverweit else interaction.permissions
    if getattr(rechte, recht):
        return True
    await nur_ich_sehe(interaction, f"Dafür brauchst du das Recht „{name}“.")
    return False
