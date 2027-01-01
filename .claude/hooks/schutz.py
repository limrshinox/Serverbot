"""Hält Claude von Zugangsdaten fern und verhindert, dass sie ins öffentliche Projekt kommen.

Ein Netz für Versehen, kein Ersatz für Aufmerksamkeit: Über die Shell ließe es sich umgehen.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

GEHEIME_NAMEN = re.compile(r"^(\.env|web\.json|.*\.db)$", re.I)
NICHT_HOCHLADEN = re.compile(
    r"(^|/)(\.env|web\.json|heim\.json|server\.json|warnungen\.json|live\.json|links\.json|update\.json"
    r"|befehle\.json|[^/]+\.db|[^/]+\.ogg|overwatch-[^/]*\.zip)$|(^|/)(sicherungen|sounds|vorher)/",
    re.I,
)
TOKEN = re.compile(
    r"[MNO][\w-]{23,27}\.[\w-]{6}\.[\w-]{27,}"  # Discord
    r"|gh[pousr]_\w{30,}|github_pat_\w{30,}"
    r"|PROXMOX_TOKEN=['\"]?[^\s'\"]+![^\s'\"]+=[0-9a-f-]{30,}"
    r"|hc-ping\.com/[0-9a-f-]{30,}"
)


def halt(grund: str) -> None:
    print(grund, file=sys.stderr)
    sys.exit(2)  # 2 heißt: Aktion verhindern und Claude den Grund zeigen


def git(*befehl: str) -> str:
    ordner = os.environ.get("CLAUDE_PROJECT_DIR", ".")
    return subprocess.run(
        ["git", "-C", ordner, *befehl], capture_output=True, text=True, errors="replace", timeout=15
    ).stdout


def main() -> None:
    eingabe = json.load(sys.stdin)
    daten = eingabe.get("tool_input", {})
    datei = daten.get("file_path") or daten.get("notebook_path")
    if datei:
        if GEHEIME_NAMEN.match(Path(datei).name):
            halt(f"{Path(datei).name} enthält Zugangsdaten oder persönliche Daten. Nicht öffnen oder ändern.")
        neu = str(daten.get("content") or daten.get("new_string") or "")
        if TOKEN.search(neu):
            halt("Der Text enthält einen echten Token. Das Projekt ist öffentlich.")
        return
    befehl = str(daten.get("command", ""))
    if not re.search(r"\bgit\b.*\b(commit|push)\b", befehl, re.S):
        return
    dateien = set(git("ls-files").splitlines()) | set(git("diff", "--cached", "--name-only").splitlines())
    schlecht = sorted(d for d in dateien if NICHT_HOCHLADEN.search(d))
    if schlecht:
        halt("Diese Dateien dürfen nicht ins öffentliche Projekt: " + ", ".join(schlecht[:5]))
    # was neu dazukommt: vorgemerkte und noch nicht hochgeladene Änderungen
    aenderungen = git("diff", "HEAD") + git("log", "-p", "--branches", "--not", "--remotes")
    if TOKEN.search(aenderungen):
        halt("In den Änderungen steckt ein echter Token. Entfernen und den Token sofort zurücksetzen.")


if __name__ == "__main__":
    main()
