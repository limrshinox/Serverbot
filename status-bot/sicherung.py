"""Sichert die Einstellungen und Daten des Bots und stellt sie wieder her.

Zugangsdaten (Discord-Token, Proxmox-Token, Passwort der Weboberfläche) sind absichtlich
nicht dabei, damit eine Sicherung gefahrlos woanders liegen kann.
"""

import io
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
import zlib
from contextlib import closing
from datetime import datetime
from pathlib import Path

ORDNER = Path(__file__).resolve().parent
BEHALTEN = 7
GRENZE = 100 * 1024**2
JSON_DATEIEN = ("heim.json", "server.json", "live.json", "warnungen.json", "links.json")
SOUND_DATEIEN = ("liste.json", "einstellungen.json")
# Nur diese Zeilen der .env werden gesichert, alles andere gilt als geheim
ENV_ERLAUBT = (
    "SERVER_NAME",
    "DIENSTE",
    "WARN_PLATTE",
    "WARN_RAM",
    "WARN_TEMP",
    "BERICHT_STUNDE",
    "BACKUP_SPEICHER",
    "SICHERUNG_ORDNER",
    "SICHERUNG_EXTERN",
    "PROXMOX_URL",
    "PROXMOX_NODE",
    "PROXMOX_FINGERPRINT",
    "WEB_PORT",
)
TABELLEN = {"werte", "temperatur", "ereignisse", "verwarnungen"}


class StickFehlt(ValueError):
    """Der zweite Ordner ist nicht da. Davor warnt schon die Überwachung."""


def eigener_ordner() -> Path:
    return ORDNER / "sicherungen"


def env_lesen() -> dict[str, str]:
    from dotenv import dotenv_values

    werte = dotenv_values(ORDNER / ".env", encoding="utf-8-sig", interpolate=False)
    return {k: werte[k] for k in ENV_ERLAUBT if werte.get(k)}


def erstellen(mit_verlauf: bool = True) -> bytes:
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("overwatch.json", json.dumps({"art": "sicherung", "zeit": int(time.time())}))
        z.writestr("einstellungen.json", json.dumps(env_lesen(), ensure_ascii=False))
        for name in JSON_DATEIEN:
            if (ORDNER / name).exists():
                z.write(ORDNER / name, name)
        for datei in sorted((ORDNER / "sounds").glob("*")):
            if datei.suffix == ".ogg" or datei.name in SOUND_DATEIEN:
                z.write(datei, f"sounds/{datei.name}")
        if mit_verlauf and (ORDNER / "verlauf.db").exists():
            with tempfile.TemporaryDirectory() as t:
                kopie = Path(t) / "kopie.db"
                # eigene Kopierfunktion von SQLite, damit ein Schreibzugriff nichts zerreißt
                with (
                    closing(sqlite3.connect(ORDNER / "verlauf.db")) as von,
                    closing(sqlite3.connect(kopie)) as nach,
                ):
                    von.backup(nach)
                    nach.execute("DROP TABLE IF EXISTS fehler")
                    nach.commit()
                    nach.execute("VACUUM")  # sonst bleiben gelöschte Texte in der Datei lesbar
                z.write(kopie, "verlauf.db")
    return puffer.getvalue()


def erstellen_soweit_moeglich() -> tuple[bytes, sqlite3.Error | None]:
    """Lässt den Verlauf weg, wenn er nicht lesbar ist, und gibt dann auch den Fehler zurück."""
    try:
        return erstellen(), None
    except sqlite3.Error as fehler:
        return erstellen(mit_verlauf=False), fehler


def zweiter_ordner() -> Path | None:
    ziel = env_lesen().get("SICHERUNG_ORDNER")
    return Path(ziel) if ziel else None


def ist_extern(ordner: Path) -> bool:
    """Ob der Ordner auf einem anderen Laufwerk liegt als der Bot."""
    return ordner.stat().st_dev != ORDNER.stat().st_dev


def ordner_da(ordner: Path) -> bool:
    """Ohne Stick kann an derselben Stelle ein leerer Ordner auf der SD-Karte liegen."""
    try:
        return ordner.is_dir() and (not env_lesen().get("SICHERUNG_EXTERN") or ist_extern(ordner))
    except OSError:
        return False


def ablegen(ordner: Path, inhalt: bytes, art: str = "auto") -> Path:
    ordner.mkdir(exist_ok=True)
    ziel = ordner / f"overwatch-{art}-{datetime.now():%Y-%m-%d-%H%M%S}.zip"
    neu = ziel.with_suffix(".neu")
    griff = os.open(neu, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(griff, "wb") as f:
            f.write(inhalt)
        os.replace(neu, ziel)
    except OSError:
        neu.unlink(missing_ok=True)  # ein voller Stick soll nicht noch voller werden
        raise
    for alt in sorted(ordner.glob(f"overwatch-{art}-*.zip"))[:-BEHALTEN]:
        alt.unlink()
    return ziel


def automatisch() -> None:
    inhalt, problem = erstellen_soweit_moeglich()
    ablegen(eigener_ordner(), inhalt)
    zweiter = zweiter_ordner()
    if zweiter:
        # Ist der Stick nicht eingesteckt, darf kein Ordner auf der SD-Karte entstehen
        if not ordner_da(zweiter):
            raise StickFehlt(f"Der Ordner {zweiter} ist nicht da. Ist das Laufwerk angeschlossen?")
        ablegen(zweiter, inhalt)
    if problem:
        raise ValueError(f"Der Verlauf fehlt darin, er ist nicht lesbar ({problem}).")


def faellig(jetzt: datetime) -> bool:
    """Einmal pro Nacht ab 3 Uhr. War der Pi da aus, wird es später am Tag nachgeholt."""
    return jetzt.hour >= 3 and letzte_automatische() < jetzt.replace(hour=3, minute=0, second=0).timestamp()


def letzte_automatische() -> float:
    return max((p.stat().st_mtime for p in eigener_ordner().glob("overwatch-auto-*.zip")), default=0)


def lesen(inhalt: bytes) -> dict[str, bytes]:
    """Prüft eine Sicherung, ohne etwas zu verändern."""
    dateien: dict[str, bytes] = {}
    summe = 0
    try:
        with zipfile.ZipFile(io.BytesIO(inhalt)) as z:
            for info in z.infolist():
                name = info.filename
                bekannt = (
                    name in (*JSON_DATEIEN, "overwatch.json", "einstellungen.json", "verlauf.db")
                    or name in [f"sounds/{n}" for n in SOUND_DATEIEN]
                    or re.fullmatch(r"sounds/[0-9a-f]{12}\.ogg", name)
                )
                if not bekannt:
                    continue
                summe += info.file_size
                if summe > GRENZE:
                    raise ValueError("Die Sicherung ist zu groß.")
                dateien[name] = z.read(info)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error):
        raise ValueError("Das ist keine lesbare ZIP-Datei.") from None
    try:
        kennung = json.loads(dateien.pop("overwatch.json"))
        if kennung["art"] != "sicherung":
            raise ValueError
        for name, daten in dateien.items():
            if name.endswith(".json"):
                art = list if name in ("links.json", "sounds/liste.json") else dict
                if not isinstance(json.loads(daten), art):
                    raise ValueError
    except (KeyError, TypeError, ValueError):
        raise ValueError("Das ist keine Sicherung von Overwatch.") from None
    if any(n.endswith(".ogg") and not d.startswith(b"OggS") for n, d in dateien.items()):
        raise ValueError("Ein Sound in der Sicherung ist beschädigt.")
    if "verlauf.db" in dateien:
        db_pruefen(dateien["verlauf.db"])
    return dateien


def db_pruefen(inhalt: bytes) -> None:
    with tempfile.TemporaryDirectory() as t:
        pfad = Path(t) / "pruefen.db"
        pfad.write_bytes(inhalt)
        try:
            with closing(sqlite3.connect(pfad)) as db:
                heil = db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                dinge = db.execute("SELECT type, name FROM sqlite_master").fetchall()
        except sqlite3.Error:
            heil, dinge = False, []
    # Trigger und Ansichten könnten später unbemerkt etwas ausführen
    fremd = [n for art, n in dinge if art not in ("table", "index") or (art == "table" and n not in TABELLEN)]
    if not heil or fremd:
        raise ValueError("Der Verlauf in der Sicherung ist beschädigt.")


def db_einspielen(inhalt: bytes) -> None:
    """Überträgt den Inhalt mit SQLite. Die Datei auszutauschen stört den laufenden Bot."""
    with tempfile.TemporaryDirectory() as t:
        quelle = Path(t) / "neu.db"
        quelle.write_bytes(inhalt)
        with closing(sqlite3.connect(quelle)) as von, closing(sqlite3.connect(ORDNER / "verlauf.db")) as nach:
            von.backup(nach)


def einspielen(dateien: dict[str, bytes], env_aendern, sauber) -> list[str]:
    """Ersetzt die Daten. Der jetzige Stand wird vorher selbst gesichert.

    Gibt die Namen der Einstellungen zurück, die sich nicht übernehmen ließen.
    """
    werte, weg = {}, []
    for name, wert in json.loads(dateien.get("einstellungen.json", b"{}")).items():
        if name in ENV_ERLAUBT:
            try:
                werte[name] = sauber(wert, name, 4000)
            except ValueError:
                weg.append(name)
    if "SICHERUNG_ORDNER" in werte:
        werte.setdefault("SICHERUNG_EXTERN", "")  # gehört zum Ordner, nicht zum bisherigen
    jetzt, problem = erstellen_soweit_moeglich()
    # Nur eine wirklich kaputte Datei beiseitelegen, nicht bei voller Platte oder Sperre
    if problem and type(problem) is not sqlite3.DatabaseError:
        raise ValueError(f"Der jetzige Verlauf lässt sich gerade nicht sichern: {problem}")
    ablegen(eigener_ordner(), jetzt, "vorher")
    if problem:
        os.replace(ORDNER / "verlauf.db", ORDNER / "verlauf-kaputt.db")
        (ORDNER / "verlauf.db-journal").unlink(missing_ok=True)
    if "verlauf.db" in dateien:  # zuerst, denn das kann scheitern
        try:
            db_einspielen(dateien["verlauf.db"])
        except sqlite3.Error as fehler:
            raise ValueError(f"Der Verlauf ließ sich nicht übertragen: {fehler}") from None
    if werte:
        env_aendern(ORDNER / ".env", werte)
    if any(n.startswith("sounds/") for n in dateien):
        shutil.rmtree(ORDNER / "sounds", ignore_errors=True)
        (ORDNER / "sounds").mkdir()
    for name, inhalt in dateien.items():
        if name in ("einstellungen.json", "verlauf.db"):
            continue
        ziel = ORDNER / name
        neu = ziel.with_name(ziel.name + ".neu")
        neu.write_bytes(inhalt)
        os.replace(neu, ziel)
    return weg
