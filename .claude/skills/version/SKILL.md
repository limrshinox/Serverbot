---
name: version
description: Neue Version von Overwatch prüfen und auf GitHub veröffentlichen, damit der Raspberry Pi sie installieren kann
disable-model-invocation: true
argument-hint: "[Versionsnummer, z. B. 1.4]"
---

Veröffentliche eine neue Version. Gewünschte Nummer: $ARGUMENTS (leer = letzte Stelle um eins erhöhen).

1. `git fetch origin` und `git status`. Gibt es auf `origin/main` Neues, zuerst übernehmen. Unklare fremde Änderungen zeigen und nachfragen.
2. `VERSION` in `status-bot/bot.py` und `version` in `version.json` auf dieselbe Nummer setzen. Sie muss höher sein als die auf `origin/main`.
3. In `version.json` unter `neu` höchstens fünf kurze Punkte, auf Deutsch und aus Sicht des Nutzers. Das steht so in Discord und auf der Seite.
4. `status-bot/ANLEITUNG.md` anpassen, wenn sich etwas an der Bedienung ändert.
5. `ruff check status-bot`, `ruff format --check status-bot` und `bash tests/alle.sh`. Schlägt etwas fehl: beheben, nicht veröffentlichen.
6. Prüfen, dass die Version auf `origin/main` die neue annimmt: ZIP im GitHub-Aufbau bauen und mit dem alten `web.update_lesen` und `web.update_pruefen` einlesen.
7. `git add`, geänderte Dateien ansehen, Commit `Version X: Kurzbeschreibung`, `git push origin main`.
8. Warten, bis https://raw.githubusercontent.com/limrshinox/Serverbot/main/version.json die neue Nummer zeigt.
9. Kurz sagen, was neu ist, was nur nachgestellt getestet wurde und ob `install-pi.sh` neu laufen muss.
