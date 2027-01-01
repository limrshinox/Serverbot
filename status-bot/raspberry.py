"""Systemupdates für den Raspberry Pi."""

import asyncio
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

PI_ORDNER = Path("/var/lib/overwatch")
PI_SKRIPT = Path("/usr/local/sbin/overwatch-update")
PI_ZEILE = re.compile(r"^([^/\s]+)/(\S+) (\S+) \S+ \[upgradable from: ([^\]]+)\]$")


@dataclass
class Paket:
    name: str
    neu: str
    alt: str
    sicherheit: bool


async def pi_pakete() -> list[Paket]:
    """Verfügbare Updates laut der zuletzt geladenen Paketliste."""
    if not shutil.which("apt"):
        return []
    p = await asyncio.create_subprocess_exec(
        "apt",
        "list",
        "--upgradable",
        env={**os.environ, "LC_ALL": "C"},
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        ausgabe, _ = await asyncio.wait_for(p.communicate(), 60)
    except asyncio.TimeoutError:
        p.kill()
        await p.wait()
        return []
    treffer = map(PI_ZEILE.match, ausgabe.decode(errors="replace").splitlines())
    pakete = [Paket(t[1], t[3], t[4], "security" in t[2]) for t in treffer if t]
    return sorted(pakete, key=lambda p: (not p.sicherheit, p.name))


def anzahl_updates(pakete: list[Paket]) -> str:
    text = "1 Update" if len(pakete) == 1 else f"{len(pakete)} Updates"
    wichtig = sum(p.sicherheit for p in pakete)
    if wichtig:
        text += f", davon {wichtig} für die Sicherheit"
    return text


def pi_ergebnis() -> dict:
    """Was der letzte Lauf ergeben hat: zeit, aktion und ok."""
    try:
        daten = json.loads((PI_ORDNER / "ergebnis.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return daten if isinstance(daten, dict) else {}


def pi_neustart_noetig() -> bool:
    """Wahr, wenn ein neuerer Systemkern installiert ist als der, der gerade läuft."""
    if Path("/run/reboot-required").exists():
        return True
    if not hasattr(os, "uname"):
        return False

    def version(name: str) -> tuple[int, ...]:
        return tuple(int(z) for z in re.findall(r"\d+", name.split("+")[0]))

    laeuft = os.uname().release
    # nur Kerne derselben Sorte vergleichen, auf dem Pi sind mehrere installiert
    kern, plus, sorte = laeuft.partition("+")
    if not plus:
        return False
    try:
        kerne = [p.name for p in Path("/lib/modules").iterdir()]
    except OSError:
        return False
    return any(k.partition("+")[2] == sorte and version(k) > version(kern) for k in kerne)
