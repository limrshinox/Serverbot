"""Zusätzliche Laufwerke an dem Gerät, auf dem der Bot läuft, zum Beispiel ein USB-Stick."""

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path

import psutil

import sicherung


@dataclass
class Laufwerk:
    name: str
    ort: str
    belegt: float  # Bytes
    gesamt: float
    letzte_sicherung: float | None  # nur, wenn die Sicherungen hier landen


@dataclass
class Stand:
    laufwerke: list[Laufwerk]
    fehlt: bool = False  # der eingestellte Sicherungsordner ist nicht erreichbar


def ist_usb(geraet: str) -> bool:
    return "/usb" in os.path.realpath(f"/sys/class/block/{Path(geraet).name}")


def einlesen() -> Stand:
    ziel = sicherung.zweiter_ordner()
    fehlt = ziel is not None and not sicherung.ordner_da(ziel)
    if os.name != "posix":
        return Stand([], fehlt)
    teile = psutil.disk_partitions(all=False)
    system = {t.device for t in teile if t.mountpoint == "/"}
    gefunden: dict[str, Laufwerk] = {}
    for t in teile:
        fremd = not t.device.startswith("/dev/sd") or t.mountpoint.startswith("/boot")
        if fremd or t.device in system or t.device in gefunden:
            continue
        try:
            platz = psutil.disk_usage(t.mountpoint)
        except OSError:
            continue  # gerade abgezogen oder nicht lesbar
        zeit = None
        if ziel and not fehlt and ziel.is_relative_to(t.mountpoint):
            zeit = max((p.stat().st_mtime for p in ziel.glob("overwatch-auto-*.zip")), default=0)
        name = "USB-Stick" if ist_usb(t.device) else f"Laufwerk {Path(t.mountpoint).name}"
        gefunden[t.device] = Laufwerk(name, t.mountpoint, platz.used, platz.total, zeit)
    liste = list(gefunden.values())
    if len({x.name for x in liste}) < len(liste):
        for x in liste:
            x.name += f" {Path(x.ort).name}"
    return Stand(liste, fehlt)


_abfrage: asyncio.Task | None = None


async def stand() -> Stand:
    """Ein hängendes Laufwerk darf den Bot nicht aufhalten."""
    global _abfrage
    # Hängt das Laufwerk, auf die laufende Abfrage warten, statt immer neue zu starten
    if _abfrage is None or _abfrage.done():
        _abfrage = asyncio.create_task(asyncio.to_thread(einlesen))
    try:
        return await asyncio.wait_for(asyncio.shield(_abfrage), 5)
    except (asyncio.TimeoutError, OSError):
        return Stand([], sicherung.zweiter_ordner() is not None)
