"""Ein Zugang zu allen Modulen des Bots, damit Tests nicht wissen müssen, was wo liegt.

Lesen nimmt das erste passende Modul, Setzen ändert den Namen überall, wo es ihn gibt.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "status-bot"))
import bot, darstellung, datenbank, gemeinschaft, homelab, kern, konfig, laufwerke, meldungen, moderation  # noqa: E401, E402
import pve, raspberry, ruecknahme, soundbefehle, ueberwachung, versionen  # noqa: E401, E402

MODULE = [kern, konfig, datenbank, meldungen, pve, darstellung, ueberwachung, raspberry, laufwerke, homelab,
          moderation, gemeinschaft, soundbefehle, versionen, ruecknahme, bot]


class Fassade:
    def __getattr__(self, name):
        for m in MODULE:
            if name in vars(m):
                return vars(m)[name]
        raise AttributeError(name)

    def __setattr__(self, name, wert):
        ziele = [m for m in MODULE if name in vars(m)]
        for m in ziele or [kern]:  # eigene Namen eines Tests landen in kern
            setattr(m, name, wert)


b = Fassade()
