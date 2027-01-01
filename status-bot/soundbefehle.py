"""Eigene Befehle, die einen Sound als Sprachnachricht schicken."""

import array
import asyncio
import base64
import io
import json
import os
import random
import re
import secrets
import sys
import time
from pathlib import Path

import discord
from discord import app_commands

import datenbank
import homelab
import kern
import konfig
import meldungen

SOUND_SEKUNDEN = 60  # längere Dateien werden abgeschnitten
SOUND_ANZAHL = 50
SOUND_BEFEHLE_HOECHSTENS = 20
SOUND_STANDARD = {"befehle": ["aidaa", "uganda"], "pause": 15}


def sound_einstellungen() -> dict:
    """befehle: Namen der Soundbefehle, pause: Sekunden Wartezeit pro Person."""
    try:
        daten = json.loads((konfig.SOUNDORDNER / "einstellungen.json").read_text(encoding="utf-8"))
        return {"befehle": list(daten["befehle"]), "pause": int(daten["pause"])}
    except (OSError, ValueError, KeyError, TypeError):
        return {"befehle": list(SOUND_STANDARD["befehle"]), "pause": SOUND_STANDARD["pause"]}


def sound_einstellungen_schreiben(**werte) -> None:
    konfig.SOUNDORDNER.mkdir(exist_ok=True)
    neu = konfig.SOUNDORDNER / "einstellungen.neu"
    neu.write_text(json.dumps({**sound_einstellungen(), **werte}, ensure_ascii=False), encoding="utf-8")
    os.replace(neu, konfig.SOUNDORDNER / "einstellungen.json")


async def soundbefehl_anlegen(eingabe: str) -> tuple[str, bool]:
    """Gibt den Namen zurück und ob Discord den Befehl schon bestätigt hat."""
    name = eingabe.strip().removeprefix("/").lower()
    befehle = sound_einstellungen()["befehle"]
    if not re.fullmatch(r"[a-z0-9äöüß_-]{1,32}", name):
        raise ValueError("Erlaubt sind 1 bis 32 Buchstaben, Zahlen, - und _, ohne Leerzeichen.")
    vergeben = {b.name for b in (*kern.bot.heim_befehle, *homelab.proxmox_befehle())} | kern.UEBERALL
    if name in befehle or name in vergeben:
        raise ValueError(f"/{name} gibt es schon.")
    if len(befehle) >= SOUND_BEFEHLE_HOECHSTENS:
        raise ValueError(f"Mehr als {SOUND_BEFEHLE_HOECHSTENS} Soundbefehle gehen nicht.")
    sound_einstellungen_schreiben(befehle=[*befehle, name])
    try:
        sofort = await kern.anmelden_mit_frist()
    except discord.HTTPException as fehler:
        datenbank.hinweis(f"/{name} nicht angemeldet: {fehler}")
        sound_einstellungen_schreiben(befehle=befehle)
        raise ValueError("Discord hat den Befehl abgelehnt. Versuch es später noch einmal.") from None
    return name, sofort


async def soundbefehl_loeschen(name: str) -> None:
    """Entfernt den Befehl samt seinen Sounds."""
    befehle = sound_einstellungen()["befehle"]
    if name not in befehle:
        raise ValueError("Diesen Befehl gibt es nicht.")
    sound_einstellungen_schreiben(befehle=[b for b in befehle if b != name])
    try:
        await kern.anmelden_mit_frist()
    except discord.HTTPException as fehler:
        datenbank.hinweis(f"/{name} nicht entfernt: {fehler}")
        sound_einstellungen_schreiben(befehle=befehle)
        raise ValueError("Discord hat das abgelehnt. Versuch es später noch einmal.") from None
    for s in sounds_lesen(name):
        sound_loeschen(s["id"])


def sounds_lesen(befehl: str | None = None) -> list[dict]:
    """Alle Sounds oder nur die eines Befehls."""
    try:
        liste = json.loads((konfig.SOUNDORDNER / "liste.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    for s in liste:
        s.setdefault("befehl", "aidaa")  # aus der Zeit, als es nur einen Befehl gab
    return [s for s in liste if befehl in (None, s["befehl"])]


def sounds_schreiben(liste: list[dict]) -> None:
    konfig.SOUNDORDNER.mkdir(exist_ok=True)
    neu = konfig.SOUNDORDNER / "liste.neu"
    neu.write_text(json.dumps(liste, ensure_ascii=False), encoding="utf-8")
    os.replace(neu, konfig.SOUNDORDNER / "liste.json")


async def ffmpeg(*optionen: str) -> bytes:
    from imageio_ffmpeg import get_ffmpeg_exe

    p = await asyncio.create_subprocess_exec(
        # -protocol_whitelist: eine präparierte Datei darf nichts nachladen
        get_ffmpeg_exe(),
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-protocol_whitelist",
        "file,pipe",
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
        datenbank.hinweis(f"ffmpeg: {fehler.decode(errors='replace')[-300:]}")
        raise ValueError("Die Datei enthält keinen lesbaren Ton.")
    return ausgabe


async def sound_hinzufuegen(name: str, quelle: Path, befehl: str) -> dict:
    """Wandelt eine Audiodatei in das Format der Discord-Sprachnachrichten um."""
    liste = sounds_lesen()
    if len(liste) >= SOUND_ANZAHL:
        raise ValueError(f"Mehr als {SOUND_ANZAHL} Sounds gehen nicht. Lösche zuerst einen.")
    if any(s["name"].lower() == name.lower() and s["befehl"] == befehl for s in liste):
        raise ValueError(f"Bei /{befehl} gibt es diesen Namen schon.")
    konfig.SOUNDORDNER.mkdir(exist_ok=True)
    kennung = secrets.token_hex(6)
    ziel = konfig.SOUNDORDNER / f"{kennung}.ogg"
    try:
        await ffmpeg(
            "-i",
            str(quelle),
            "-t",
            str(SOUND_SEKUNDEN),
            "-map",
            "0:a:0",
            "-map_metadata",
            "-1",
            "-ac",
            "2",
            "-ar",
            "48000",
            "-c:a",
            "libopus",
            "-b:a",
            "64k",
            str(ziel),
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
        (konfig.SOUNDORDNER / f"{eintrag['id']}.ogg").unlink(missing_ok=True)
    return eintrag


async def sprachnachricht_senden(kanal_id: int, sound: dict) -> None:
    # discord.py kann noch keine Sprachnachrichten, deshalb direkt über die Discord-API
    daten = (konfig.SOUNDORDNER / f"{sound['id']}.ogg").read_bytes()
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
    await kern.bot.http.request(weg, files=[datei], form=formular)


sound_zuletzt: dict[int, float] = {}


async def sound_schicken(interaction: discord.Interaction, befehl: str, sound: str | None) -> None:
    liste = sounds_lesen(befehl)
    if not liste:
        await meldungen.nur_ich_sehe(interaction, f"Für /{befehl} gibt es noch keine Sounds.")
        return
    if sound:
        gesucht = sound.strip().lower()
        gewaehlt = next((s for s in liste if gesucht in (s["id"], s["name"].lower())), None)
        if gewaehlt is None:
            await meldungen.nur_ich_sehe(
                interaction, "Diesen Sound gibt es nicht. Bitte aus der Liste auswählen."
            )
            return
    else:
        gewaehlt = random.choice(liste)
    # Die Nachricht kommt vom Bot, deshalb müssen die Rechte der Person selbst geprüft werden
    if not (interaction.permissions.send_messages and interaction.permissions.send_voice_messages):
        await meldungen.nur_ich_sehe(
            interaction, "Du darfst in diesem Kanal keine Sprachnachrichten schicken."
        )
        return
    jetzt = time.monotonic()
    pause = sound_einstellungen()["pause"]
    warten = sound_zuletzt.get(interaction.user.id, -float("inf")) + pause - jetzt
    if warten > 0:
        await meldungen.nur_ich_sehe(interaction, f"Warte noch {int(warten) + 1} Sekunden.")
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
        datenbank.hinweis(f"Sprachnachricht: {fehler}")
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
    async def vorschlaege(interaction: discord.Interaction, eingabe: str) -> list[app_commands.Choice[str]]:
        return [
            app_commands.Choice(name=s["name"], value=s["id"])
            for s in sorted(sounds_lesen(befehl), key=lambda s: s["name"].lower())
            if eingabe.lower() in s["name"].lower()
        ][:25]

    return ausfuehren
