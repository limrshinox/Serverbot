# Overwatch

Discord-Bot für ein Homelab mit Weboberfläche. Läuft als systemd-Dienst `status-bot` auf einem Raspberry Pi 5. Der Besitzer programmiert nicht selbst: Erklärungen auf Deutsch, kurz und ohne Fachwörter, Befehle zum Kopieren.

## Aufbau (`status-bot/`)

- `bot.py` startet nur. `konfig.py` enthält Einstellungen aus der `.env` und alle Pfade.
- `kern.py`: Discord-Verbindung, Hintergrundaufgaben, welcher Server welche Befehle bekommt
- Befehle: `homelab.py` (nur Heimserver), `moderation.py`, `gemeinschaft.py`, `soundbefehle.py` (jeder Server)
- `pve.py`, `laufwerke.py`, `raspberry.py` lesen Werte, `ueberwachung.py` warnt, `darstellung.py` zeigt an
- `web.py` und `web.html`: Weboberfläche. `sicherung.py`, `versionen.py`, `ruecknahme.py`: Sicherung und Updates

Andere Module immer als `modul.name` benutzen, nie `from modul import name`. Einstellungen wie `konfig.DIENSTE` ändern sich im Betrieb, und die Tests ersetzen Namen im Modul.

## Regeln

- **Das Projekt ist öffentlich.** Nie hochladen: `.env`, `web.json`, `*.db`, Sounds, Sicherungen, Token, echte IP-Adressen oder Namen.
- **Homelab-Daten bleiben auf dem Heimserver.** Neue Homelab-Befehle gehören in `homelab.py`. Ein Befehl gilt nur dann auf jedem Server, wenn er in `kern.BEREICHE` steht.
- Container schalten, Backup und Neustart darf nur der Besitzer des Bots, immer mit Rückfrage.
- Moderation prüft Rechte und Rangfolge selbst (`hat_recht`, `mod_problem`), nicht nur über Discord.
- In `web.html` Texte nur über `textContent` einsetzen, nie `innerHTML`. Update, Wiederherstellen und Neustart brauchen eine Freigabe mit Passwort.
- Sicherungen enthalten keine Zugangsdaten. Neue `.env`-Werte nur dann in `sicherung.ENV_ERLAUBT`, wenn sie nicht geheim sind.
- `ruecknahme.py` darf nur `konfig` und `datenbank` importieren. Sonst kann sie eine kaputte Version nicht mehr zurücknehmen.
- Fehler mit `datenbank.hinweis(...)` melden, damit sie in der Weboberfläche stehen.
- Neue Dateien in `status-bot/` heißen `[a-z_]+.py` oder `.html`, sonst nimmt das Update sie nicht mit.
- Braucht eine Änderung höhere Rechte auf dem Pi, muss der Besitzer `install-pi.sh` neu ausführen. Das ausdrücklich dazusagen.

## Prüfen

```
pip install -r status-bot/requirements.txt ruff
bash tests/alle.sh
ruff check status-bot && ruff format --check status-bot
```

Tests sprechen nicht mit echtem Discord oder Proxmox. Beim Zusammenfassen sagen, was nur nachgestellt wurde.

## Neue Version

Der Pi vergleicht `version.json` auf `main` mit `VERSION` in `bot.py`. Alles auf `main` kann auf dem Pi landen, deshalb nur geprüften Stand hochladen. Ablauf: `.claude/skills/version/SKILL.md`
