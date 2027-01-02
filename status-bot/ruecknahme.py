"""Holt die vorherige Version zurück, wenn ein Update mehrmals abstürzt.

Braucht absichtlich fast nichts vom restlichen Bot, damit es auch dann noch läuft.
"""

import json
import os
import shutil
from pathlib import Path

import datenbank
import konfig


def update_stand() -> dict | None:
    try:
        stand = json.loads(konfig.UPDATEDATEI.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return stand if isinstance(stand, dict) else None


def update_stand_schreiben(stand: dict) -> None:
    # absichtlich nicht konfig.schreiben: mitten in einer Rücknahme kann konfig.py die alte sein
    neu = konfig.UPDATEDATEI.with_name("update.json.neu")
    neu.write_text(json.dumps(stand), encoding="utf-8")
    os.replace(neu, konfig.UPDATEDATEI)


def update_zuruecknehmen() -> bool:
    """Zählt die Starts nach einem Update. Beim vierten ohne Erfolg kommt die alte Version zurück."""
    stand = update_stand()
    if stand is None:
        return False
    stand["starts"] = int(stand.get("starts", 0)) + 1
    update_stand_schreiben(stand)
    if stand["starts"] <= 3:
        return False
    for name in stand.get("dateien", []):
        alt = konfig.ORDNER / "vorher" / Path(name).name
        if alt.exists():
            neu = konfig.ORDNER / f"{alt.name}.neu"
            shutil.copy2(alt, neu)
            os.replace(neu, konfig.ORDNER / alt.name)
    konfig.UPDATEDATEI.unlink(missing_ok=True)
    datenbank.hinweis(
        f"Version {konfig.VERSION} ist mehrmals abgestürzt. Die vorherige Version läuft wieder."
    )
    datenbank.protokoll("warnung", f"Version {konfig.VERSION} zurückgenommen, sie ist mehrmals abgestürzt")
    return True


def kein_netz() -> None:
    """Ohne Internet kann auch eine gute Version nicht starten, das zählt nicht als Absturz."""
    stand = update_stand()
    if stand:
        stand["starts"] = max(0, int(stand.get("starts", 1)) - 1)
        update_stand_schreiben(stand)
