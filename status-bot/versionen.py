"""Sucht auf GitHub nach neuen Versionen."""

import asyncio
import json
import re

import datenbank
import kern
import konfig
import ruecknahme


def version_zahl(text: str) -> tuple[int, ...]:
    if not re.fullmatch(r"\d{1,4}(\.\d{1,4}){0,3}", text):
        raise ValueError("Die Versionsnummer ist ungültig.")
    return tuple(map(int, text.split(".")))


async def neue_version_suchen() -> dict | None:
    """Schaut auf GitHub nach. Gibt version und neu zurück, wenn es etwas Neueres gibt."""
    async with kern.bot.http_session.get(konfig.VERSION_ADRESSE) as antwort:
        antwort.raise_for_status()
        daten = json.loads(await antwort.text())
    version = str(daten["version"])
    neuer = version_zahl(version) > version_zahl(konfig.VERSION)
    neu = [str(n)[:300] for n in daten.get("neu", [])[:20]]
    kern.bot.neue_version = {"version": version, "neu": neu} if neuer else None
    return kern.bot.neue_version


async def update_bestaetigen() -> None:
    """Läuft die neue Version eine Minute lang, gilt sie als in Ordnung."""
    if ruecknahme.update_stand() is None:
        return
    await asyncio.sleep(60)
    konfig.UPDATEDATEI.unlink(missing_ok=True)
    datenbank.protokoll("gut", f"Version {konfig.VERSION} läuft")
