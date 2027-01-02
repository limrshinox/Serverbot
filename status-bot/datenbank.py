"""Messwerte, Protokoll und Fehlerliste in einer SQLite-Datei."""

import logging
import re
import socket
import sqlite3
import time
import traceback
from contextlib import closing

import konfig

AUFHEBEN = 8 * 86400  # Messwerte so viele Sekunden behalten
# Getrennt speichern, damit sich PC und Server nach dem Umzug nicht vermischen
QUELLE = f"{konfig.PVE_URL}/{konfig.PVE_NODE}" if konfig.PVE_URL else f"lokal/{socket.gethostname()}"


def verlauf_db() -> sqlite3.Connection:
    db = sqlite3.connect(konfig.VERLAUFDATEI)
    db.execute("CREATE TABLE IF NOT EXISTS werte (zeit REAL, quelle TEXT, cpu REAL, ram REAL)")
    db.execute("CREATE INDEX IF NOT EXISTS nach_zeit ON werte (zeit)")
    db.execute("CREATE TABLE IF NOT EXISTS temperatur (zeit REAL PRIMARY KEY, grad REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS ereignisse (zeit REAL, art TEXT, text TEXT)")
    db.execute(
        "CREATE TABLE IF NOT EXISTS verwarnungen "
        "(zeit REAL, server INTEGER, nutzer INTEGER, von TEXT, grund TEXT)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS fehler (zeit REAL, anzahl INTEGER, text TEXT PRIMARY KEY, spur TEXT)"
    )
    return db


def verlauf_speichern(s) -> None:
    jetzt = time.time()
    with closing(verlauf_db()) as db, db:
        db.execute(
            "INSERT INTO werte VALUES (?, ?, ?, ?)",
            (jetzt, QUELLE, s.cpu, s.ram_belegt / s.ram_gesamt * 100),
        )
        db.execute("DELETE FROM werte WHERE zeit < ?", (jetzt - AUFHEBEN,))


def temperatur_speichern(grad: float) -> None:
    jetzt = time.time()
    with closing(verlauf_db()) as db, db:
        db.execute("INSERT OR REPLACE INTO temperatur VALUES (?, ?)", (jetzt, grad))
        db.execute("DELETE FROM temperatur WHERE zeit < ?", (jetzt - AUFHEBEN,))


def temperatur_lesen(sekunden: int) -> list[tuple[float, float]]:
    with closing(verlauf_db()) as db:
        return db.execute(
            "SELECT zeit, grad FROM temperatur WHERE zeit >= ? ORDER BY zeit",
            (time.time() - sekunden,),
        ).fetchall()


def protokoll(art: str, text: str) -> None:
    """Merkt sich ein Ereignis für die Weboberfläche. art: aktion, warnung, gut oder system."""
    jetzt = time.time()
    try:
        with closing(verlauf_db()) as db, db:
            db.execute("INSERT INTO ereignisse VALUES (?, ?, ?)", (jetzt, art, text.replace("**", "")[:500]))
            db.execute("DELETE FROM ereignisse WHERE zeit < ?", (jetzt - 90 * 86400,))
    except sqlite3.Error as fehler:  # ein fehlender Eintrag darf nichts aufhalten
        print(f"Protokoll: {fehler}")


def hinweis(text: str, spur: str = "") -> None:
    """Gibt einen Fehler aus und merkt ihn sich für die Weboberfläche."""
    for geheim in (konfig.TOKEN, konfig.PVE_TOKEN, konfig.WAECHTER_URL):
        if geheim:
            text, spur = text.replace(geheim, "***"), spur.replace(geheim, "***")
    print(text if not spur else f"{text}\n{spur}")
    try:
        with closing(verlauf_db()) as db, db:
            # gleiche Fehler zählen statt wiederholen
            db.execute(
                "INSERT INTO fehler VALUES (?, 1, ?, ?) ON CONFLICT(text) DO UPDATE "
                "SET zeit = excluded.zeit, anzahl = anzahl + 1, spur = excluded.spur",
                (time.time(), text[:500], spur[-4000:]),
            )
            db.execute(
                "DELETE FROM fehler WHERE text NOT IN (SELECT text FROM fehler ORDER BY zeit DESC LIMIT 100)"
            )
    except sqlite3.Error as fehler:
        print(f"Fehlerliste: {fehler}")


def fehler_lesen() -> list[dict]:
    with closing(verlauf_db()) as db:
        zeilen = db.execute("SELECT zeit, anzahl, text, spur FROM fehler ORDER BY zeit DESC").fetchall()
    return [dict(zip(("zeit", "anzahl", "text", "spur"), z)) for z in zeilen]


def fehler_leeren() -> None:
    with closing(verlauf_db()) as db, db:
        db.execute("DELETE FROM fehler")


class FehlerSammler(logging.Handler):
    """Nimmt Warnungen von discord.py mit auf, zum Beispiel wenn Discord den Bot ausbremst."""

    def emit(self, eintrag: logging.LogRecord) -> None:
        spur = ""
        if eintrag.exc_info and eintrag.exc_info[1]:
            spur = "".join(traceback.format_exception(eintrag.exc_info[1]))
        # Wartezeiten weglassen, damit gleiche Meldungen zusammenfallen
        text = re.sub(r"\d+\.\d+", "…", eintrag.getMessage())
        hinweis(f"discord.py: {text}", spur)


def protokoll_lesen(anzahl: int = 300) -> list[tuple[float, str, str]]:
    with closing(verlauf_db()) as db:
        return db.execute(
            "SELECT zeit, art, text FROM ereignisse ORDER BY zeit DESC LIMIT ?", (anzahl,)
        ).fetchall()


def verlauf_lesen(sekunden: int) -> list[tuple[float, float, float]]:
    with closing(verlauf_db()) as db:
        return db.execute(
            "SELECT zeit, cpu, ram FROM werte WHERE quelle = ? AND zeit >= ? ORDER BY zeit",
            (QUELLE, time.time() - sekunden),
        ).fetchall()
