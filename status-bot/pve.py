"""Werte vom eigenen Gerät und vom Proxmox-Server."""

import asyncio
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import aiohttp
import psutil
from yarl import URL

import datenbank
import konfig


@dataclass
class Status:
    laufzeit: float  # Sekunden
    cpu: float  # Prozent
    ram_belegt: float  # Bytes
    ram_gesamt: float
    platte_belegt: float
    platte_gesamt: float


def status_dieser_rechner() -> Status:
    ram = psutil.virtual_memory()
    platte = psutil.disk_usage(konfig.ORDNER.anchor)
    return Status(
        laufzeit=time.time() - psutil.boot_time(),
        cpu=psutil.cpu_percent(interval=1),
        ram_belegt=ram.total - ram.available,
        ram_gesamt=ram.total,
        platte_belegt=platte.used,
        platte_gesamt=platte.total,
    )


def eigene_temperatur() -> float | None:
    """Temperatur des Geräts, auf dem der Bot läuft. None, wenn es keine meldet."""
    try:
        return int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000
    except (OSError, ValueError):
        return None


async def proxmox(
    session: aiohttp.ClientSession,
    methode: str,
    pfad: str,
    *,
    sekunden: int = 8,
    **daten: str,
):
    """Schickt eine Anfrage an Proxmox, pfad beginnt nach /nodes/NAME/."""
    # Proxmox nutzt ein selbst erstelltes Zertifikat. Der Fingerabdruck stellt
    # sicher, dass der Bot wirklich mit deinem Server spricht.
    fingerabdruck = aiohttp.Fingerprint(bytes.fromhex(konfig.PVE_FINGERPRINT.replace(":", "")))
    async with session.request(
        methode,
        URL(f"{konfig.PVE_URL}/api2/json/nodes/{konfig.PVE_NODE}/{pfad}", encoded=True),
        headers={"Authorization": f"PVEAPIToken={konfig.PVE_TOKEN}"},
        data=daten or None,
        timeout=aiohttp.ClientTimeout(total=sekunden),
        ssl=fingerabdruck,
    ) as antwort:
        antwort.raise_for_status()
        return (await antwort.json())["data"]


async def status_proxmox(session: aiohttp.ClientSession) -> Status:
    daten = await proxmox(session, "GET", "status")
    return Status(
        laufzeit=daten["uptime"],
        cpu=daten["cpu"] * 100,
        ram_belegt=daten["memory"]["used"],
        ram_gesamt=daten["memory"]["total"],
        platte_belegt=daten["rootfs"]["used"],
        platte_gesamt=daten["rootfs"]["total"],
    )


async def hole_status(session: aiohttp.ClientSession) -> Status:
    if konfig.PVE_URL:
        return await status_proxmox(session)
    if konfig.PVE_PROBLEM:  # nicht die Werte dieses Geräts als Server ausgeben
        raise ValueError(konfig.PVE_PROBLEM)
    return await asyncio.to_thread(status_dieser_rechner)


async def dienst_laeuft(session: aiohttp.ClientSession, adresse: str) -> bool:
    try:
        # Es geht nur um "antwortet oder nicht". Im Heimnetz sind Zertifikate meist selbst erstellt.
        async with session.get(adresse, ssl=False) as antwort:
            return antwort.status < 500
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return False


@dataclass
class Gast:
    """Ein Container (lxc) oder eine virtuelle Maschine (qemu)."""

    art: str
    nummer: int
    name: str
    laeuft: bool
    laufzeit: float = 0
    cpu: float = 0  # Prozent
    ram_belegt: float = 0
    ram_gesamt: float = 0

    @property
    def pfad(self) -> str:
        return f"{self.art}/{self.nummer}"


async def hole_gaeste(session: aiohttp.ClientSession) -> list[Gast]:
    listen = await asyncio.gather(proxmox(session, "GET", "lxc"), proxmox(session, "GET", "qemu"))
    gaeste = [
        Gast(
            art=art,
            nummer=int(g["vmid"]),
            name=g.get("name") or str(g["vmid"]),
            laeuft=g["status"] == "running",
            laufzeit=g.get("uptime") or 0,
            cpu=(g.get("cpu") or 0) * 100,
            ram_belegt=g.get("mem") or 0,
            ram_gesamt=g.get("maxmem") or 0,
        )
        for art, liste in zip(("lxc", "qemu"), listen)
        for g in liste
        if not g.get("template")
    ]
    return sorted(gaeste, key=lambda g: g.nummer)


def erklaere_fehler(fehler: Exception) -> str:
    datenbank.hinweis(f"Proxmox-Fehler: {type(fehler).__name__}: {fehler}")
    if isinstance(fehler, aiohttp.ClientResponseError) and fehler.status in (401, 403):
        return "Proxmox lehnt das ab. Dem Zugang des Bots fehlt das Recht dafür, siehe ANLEITUNG.md."
    return "Das hat nicht geklappt. Details stehen im Fenster des Bots."


async def warte_auf_aufgabe(
    session: aiohttp.ClientSession, aufgabe: str, hoechstens: int = 240, pause: int = 2
) -> str | None:
    """Wartet auf eine Proxmox-Aufgabe. Ergebnis 'OK', Fehlertext oder None (dauert noch)."""
    pfad = f"tasks/{quote(aufgabe, safe='')}/status"
    ende = time.monotonic() + hoechstens
    while time.monotonic() < ende:
        await asyncio.sleep(pause)
        try:
            stand = await proxmox(session, "GET", pfad)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            continue  # kurzer Aussetzer, gleich noch einmal
        if stand["status"] == "stopped":
            return stand.get("exitstatus", "unbekannt")
    return None


def ist_eigener_container(gast: Gast) -> bool:
    return gast.name.lower() == socket.gethostname().lower()


async def backup_ziel(session: aiohttp.ClientSession) -> dict | None:
    """Der eingestellte Speicher oder der mit dem meisten freien Platz."""
    speicher = [
        sp
        for sp in await proxmox(session, "GET", "storage?content=backup&enabled=1")
        if sp.get("active") and (not konfig.BACKUP_SPEICHER or sp["storage"] == konfig.BACKUP_SPEICHER)
    ]
    return max(speicher, key=lambda sp: sp.get("avail") or 0, default=None)
