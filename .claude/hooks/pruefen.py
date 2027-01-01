"""Prüft eine geänderte Python-Datei des Bots sofort mit Ruff."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def main() -> None:
    datei = json.load(sys.stdin).get("tool_input", {}).get("file_path", "")
    ordner = Path(os.environ.get("CLAUDE_PROJECT_DIR", ".")).resolve()
    ziel = Path(datei).resolve()
    if ziel.suffix != ".py" or not ziel.is_relative_to(ordner / "status-bot") or not ziel.exists():
        return
    ruff = shutil.which("ruff")
    if not ruff:
        return  # ohne Ruff läuft alles wie gewohnt weiter
    subprocess.run([ruff, "format", "-q", str(ziel)], cwd=ordner)
    ergebnis = subprocess.run([ruff, "check", str(ziel)], cwd=ordner, capture_output=True, text=True)
    if ergebnis.returncode:
        print(ergebnis.stdout[-3000:], file=sys.stderr)
        sys.exit(2)  # Claude sieht die Meldung und behebt sie


if __name__ == "__main__":
    main()
