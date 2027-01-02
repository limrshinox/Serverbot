"""Texte, Anzeigen und Diagramme."""

import asyncio
import io
import time
from datetime import datetime

import aiohttp
import discord

import datenbank
import konfig
import laufwerke
import pve


def text_laufzeit(sekunden: float) -> str:
    minuten = int(sekunden) // 60
    tage, minuten = divmod(minuten, 24 * 60)
    stunden, minuten = divmod(minuten, 60)
    teile = []
    if tage:
        teile.append(f"{tage} Tag" if tage == 1 else f"{tage} Tage")
    if tage or stunden:
        teile.append(f"{stunden} Std.")
    teile.append(f"{minuten} Min.")
    return " ".join(teile)


JAHR = 365 * 86400


def text_tierzeit(sekunden: float) -> str:
    jahre, rest = divmod(int(sekunden), JAHR)
    if not jahre:
        return text_laufzeit(rest)
    tage = rest // 86400
    text = f"{jahre} Jahr" if jahre == 1 else f"{jahre} Jahre"
    return text + (f" {tage} Tag" if tage == 1 else f" {tage} Tage")


def text_hundejahre(sekunden: float) -> str:
    """Faustregel: Ein Jahr sind sieben Hundejahre."""
    return text_tierzeit(sekunden * 7)


def text_katzenjahre(sekunden: float) -> str:
    """Faustregel: Das erste Jahr zählt 15, das zweite 9 und jedes weitere 4 Katzenjahre."""
    erstes = min(sekunden, JAHR)
    zweites = min(max(sekunden - JAHR, 0), JAHR)
    weitere = max(sekunden - 2 * JAHR, 0)
    return text_tierzeit(erstes * 15 + zweites * 9 + weitere * 4)


def balken(prozent: float) -> str:
    voll = max(0, min(10, round(prozent / 10)))
    return f"`{'█' * voll}{'░' * (10 - voll)}` {prozent:.0f} %"


def text_speicher(belegt: float, gesamt: float) -> str:
    gb = 1024**3
    prozent = belegt / gesamt * 100 if gesamt else 0
    zahlen = f"{belegt / gb:.1f} von {gesamt / gb:.1f} GB".replace(".", ",")
    return f"{balken(prozent)}\n{zahlen}"


async def baue_anzeige(session: aiohttp.ClientSession) -> discord.Embed:
    dienste = asyncio.gather(*(pve.dienst_laeuft(session, url) for _, url in konfig.DIENSTE))
    try:
        s = await pve.hole_status(session)
    except Exception as fehler:  # der Bot soll bei jedem Abfragefehler weiterlaufen
        if not konfig.PVE_PROBLEM:  # steht seit dem Start in der Fehlerliste
            datenbank.hinweis(f"Serverabfrage fehlgeschlagen: {type(fehler).__name__}: {fehler}")
        anzeige = discord.Embed(
            title=f"🔴 {konfig.SERVER_NAME}",
            description=konfig.PVE_PROBLEM or "Der Server antwortet nicht.",
            color=discord.Color.red(),
        )
    else:
        anzeige = discord.Embed(title=f"🟢 {konfig.SERVER_NAME}", color=discord.Color.green())
        anzeige.add_field(
            name="Läuft seit",
            value=f"{text_laufzeit(s.laufzeit)}\n🐶 In Hundejahren: {text_hundejahre(s.laufzeit)}\n"
            f"🐱 In Katzenjahren: {text_katzenjahre(s.laufzeit)}",
            inline=False,
        )
        anzeige.add_field(name="Prozessor", value=balken(s.cpu), inline=False)
        anzeige.add_field(
            name="Arbeitsspeicher",
            value=text_speicher(s.ram_belegt, s.ram_gesamt),
            inline=False,
        )
        anzeige.add_field(
            name="Systemplatte",
            value=text_speicher(s.platte_belegt, s.platte_gesamt),
            inline=False,
        )

    extra = await laufwerke.stand()
    for laufwerk in extra.laufwerke:
        text = text_speicher(laufwerk.belegt, laufwerk.gesamt)
        if laufwerk.letzte_sicherung is not None:
            zeit = laufwerk.letzte_sicherung
            text += f"\nLetzte Sicherung: {f'<t:{int(zeit)}:R>' if zeit else 'noch keine'}"
        anzeige.add_field(name=laufwerk.name, value=text, inline=False)
    if extra.fehlt:
        anzeige.add_field(
            name="USB-Stick", value="⚠️ Nicht da, es wird nur auf die SD-Karte gesichert.", inline=False
        )

    ergebnisse = await dienste
    if konfig.DIENSTE:
        zeilen = [
            f"{'🟢' if laeuft else '🔴'} {name}" for (name, _), laeuft in zip(konfig.DIENSTE, ergebnisse)
        ]
        anzeige.add_field(name="Dienste", value="\n".join(zeilen)[:1024], inline=False)
    anzeige.set_footer(text="Zuletzt geprüft")
    anzeige.timestamp = discord.utils.utcnow()
    return anzeige


def kuerzen(zeilen: list[str], grenze: int) -> str:
    text = ""
    for i, zeile in enumerate(zeilen):
        if len(text) + len(zeile) > grenze - 40:
            return text + f"... und {len(zeilen) - i} weitere"
        text += zeile + "\n"
    return text


def zusammenfassen(werte: list[tuple[float, float]], schritt: int) -> tuple[list[datetime], list[float]]:
    """Bildet Mittelwerte je Zeitabschnitt. Fehlende Abschnitte bleiben eine Lücke."""
    gruppen: dict[int, list[float]] = {}
    for zeit, wert in werte:
        gruppen.setdefault(int(zeit // schritt), []).append(wert)
    x, y = [], []
    for nummer in range(min(gruppen), max(gruppen) + 1):
        gruppe = gruppen.get(nummer)
        x.append(datetime.fromtimestamp((nummer + 0.5) * schritt))
        y.append(sum(gruppe) / len(gruppe) if gruppe else float("nan"))
    return x, y


def male_verlauf(daten: list[tuple[float, float, float]], tage: int) -> io.BytesIO:
    # Erst hier laden: so startet der Bot schneller
    from matplotlib.dates import AutoDateLocator, DateFormatter
    from matplotlib.figure import Figure

    FLAECHE, TEXT, LEISE, GITTER = "#1a1a19", "#ffffff", "#c3c2b7", "#383835"
    bild = Figure(figsize=(9, 5.6), dpi=130, facecolor=FLAECHE, layout="constrained")
    bild.get_layout_engine().set(hspace=0.08, h_pad=0.12, w_pad=0.12)
    felder = bild.subplots(2, 1, sharex=True)
    jetzt = time.time()
    # Gibt es noch nicht genug Daten, beginnt das Diagramm beim ersten Messwert
    start = max(jetzt - tage * 86400, min(daten[0][0], jetzt - 600))
    spanne = jetzt - start
    schritt = 60 if spanne < 3 * 3600 else 300 if spanne <= 86400 else 1800
    for feld, spalte, name, farbe in (
        (felder[0], 1, "Prozessor", "#3987e5"),
        (felder[1], 2, "Arbeitsspeicher", "#199e70"),
    ):
        werte = [(d[0], d[spalte]) for d in daten]
        x, y = zusammenfassen(werte, schritt)
        einzeln = [w for _, w in werte]
        feld.set_facecolor(FLAECHE)
        feld.fill_between(x, y, color=farbe, alpha=0.12, linewidth=0)
        feld.plot(
            x,
            y,
            color=farbe,
            linewidth=2,
            solid_capstyle="round",
            marker="o" if len(x) < 4 else None,
            markersize=6,
        )
        feld.set_title(name, loc="left", color=TEXT, fontsize=13, fontweight="bold")
        feld.set_title(
            f"Durchschnitt {sum(einzeln) / len(einzeln):.0f} %, höchster Wert {max(einzeln):.0f} %",
            loc="right",
            color=LEISE,
            fontsize=11,
        )
        feld.set_ylim(0, 100)
        feld.set_yticks([0, 50, 100], ["0 %", "50 %", "100 %"])
        feld.grid(axis="y", color=GITTER, linewidth=0.8)
        feld.set_axisbelow(True)
        feld.tick_params(colors=LEISE, labelsize=10, length=0)
        for rand in feld.spines.values():
            rand.set_visible(False)
    felder[1].set_xlim(datetime.fromtimestamp(start), datetime.fromtimestamp(jetzt))
    felder[1].xaxis.set_major_locator(AutoDateLocator(minticks=4, maxticks=9))
    felder[1].xaxis.set_major_formatter(
        DateFormatter("%H:%M" if spanne <= 86400 else "%d.%m." if spanne > 4 * 86400 else "%d.%m. %H:%M")
    )
    puffer = io.BytesIO()
    bild.savefig(puffer, format="png", facecolor=FLAECHE)
    puffer.seek(0)
    return puffer
