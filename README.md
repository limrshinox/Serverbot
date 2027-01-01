# Overwatch

Discord-Bot für ein Homelab, mit Weboberfläche. Läuft als Dienst auf einem Raspberry Pi.

- Überwacht den Raspberry Pi und einen Proxmox-Server: Auslastung, Verlauf, Warnungen, Backups, Festplatten
- Schaltet Container und VMs, mit Rückfrage und nur für den Besitzer
- Moderation, Begrüßung, Rollen per Knopf, Umfragen und Sounds für jeden Discord-Server

Einrichtung und Bedienung: [status-bot/ANLEITUNG.md](status-bot/ANLEITUNG.md)

Token, Passwörter und Einstellungen liegen nur auf dem Gerät und gehören nie in dieses Projekt.

Tests: `pip install -r status-bot/requirements.txt && bash tests/alle.sh`
