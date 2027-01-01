"""Version in bot.py und version.json müssen gleich sein, sonst findet der Pi das Update nicht."""
import json
from pathlib import Path
from fassade import b, bot
daten=json.loads((Path(__file__).resolve().parent.parent/"version.json").read_text())
assert daten["version"]==bot.VERSION, (daten["version"],bot.VERSION)
assert b.version_zahl(bot.VERSION) and daten["neu"] and all(len(n)<=300 for n in daten["neu"])
print("VERSION OK",bot.VERSION)
