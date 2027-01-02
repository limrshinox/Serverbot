# Status-Bot

Befehle in Discord:

- `/status` zeigt einmal Laufzeit, Prozessor, Arbeitsspeicher, Systemplatte und Dienste.
- `/live` setzt eine Anzeige in den Kanal, die sich jede Minute aktualisiert. Zum Beenden die Nachricht löschen. Den Befehl sehen nur Leute mit dem Recht "Server verwalten".
- `/leeren` löscht nach einer Rückfrage alle Nachrichten im Kanal, mit `anzahl` nur die letzten. Angepinnte Nachrichten und die Live-Anzeige bleiben. Dafür braucht man das Recht "Nachrichten verwalten".
- `/verlauf` zeigt ein Diagramm von Prozessor und Arbeitsspeicher, wahlweise für 24 Stunden oder 7 Tage. Der Bot misst jede Minute. War er aus, ist dort eine Lücke.
- `/warnungen an` schickt Warnungen in den aktuellen Kanal: volle Platte, voller Arbeitsspeicher, ausgefallener Dienst oder Server. `/warnungen aus` schaltet sie ab.
- `/container` zeigt alle Container und VMs mit Laufzeit und Auslastung.
- `/updates` zeigt verfügbare Updates für Proxmox. Installieren musst du sie selbst.
- `/bericht` prüft sofort die Backups der letzten 24 Stunden, die Festplatten und die Updates. Mit eingeschalteten Warnungen kommt der Bericht auch jeden Morgen von selbst.
- `/container-neustart` startet einen einzelnen Container oder eine VM neu. Ist er aus, wird er gestartet.
- `/container-start` und `/container-stop` schalten einen Container oder eine VM ein und aus.
- `/backup` sichert einen Container oder eine VM sofort und meldet sich, wenn es fertig ist.
- `/server-neustart` startet den ganzen Server neu.

Alle Befehle für Container, Backup, Updates, Bericht und Neustart erscheinen erst, wenn Proxmox eingerichtet ist. Neustart, Start, Stop und Backup funktionieren nur für das Discord-Konto, dem der Bot im Developer Portal gehört.

## Auf dem PC starten

1. Python von https://www.python.org/downloads/ installieren.
2. Auf https://discord.com/developers/applications eine "New Application" anlegen.
3. Links auf "Bot", dann "Reset Token" und den Token kopieren.
4. `start.bat` doppelklicken und den Token in der geöffneten Datei hinter `DISCORD_TOKEN=` einfügen. Speichern und schließen.
5. Im schwarzen Fenster erscheint ein Einladungslink. Im Browser öffnen und deinen Discord-Server auswählen.
6. In Discord `/status` eingeben.

Der Bot ist online, solange das Fenster offen ist. Den Token später ändern: Datei `.env` mit dem Editor öffnen.

## Auf den Raspberry Pi umziehen

Am besten läuft der Bot auf einem Raspberry Pi. Dann bleibt er online, wenn der Server aus ist, und meldet den Ausfall selbst. Gebraucht wird Raspberry Pi OS in der **64-Bit**-Version. Der Pi muss im selben Heimnetz sein wie der Server.

1. Den Bot auf dem PC beenden. Er darf nur an einer Stelle laufen.
2. Vom PC aus auf den Pi gehen: `ssh BENUTZER@IP-DES-PI`
3. Dort die neueste Version holen und einrichten:

   ```
   sudo apt install -y git
   git clone --depth 1 https://github.com/limrshinox/Serverbot
   cp -r Serverbot/status-bot ~/ && rm -rf Serverbot
   bash status-bot/install-pi.sh
   ```

   Das Skript fragt nach dem Discord-Token und einem Passwort für die Weboberfläche.

4. In Discord `/live` und `/warnungen` noch einmal ausführen, denn diese Einstellungen bleiben auf dem PC.

Die `.env` später ändern: `nano ~/status-bot/.env`, danach `sudo systemctl restart status-bot`.
Neue Versionen installierst du über die Weboberfläche.
Solange die PROXMOX-Zeilen leer sind, zeigt der Bot die Werte des Pi.

## Discord-Funktionen

- `/willkommen an` und `/willkommen aus`: Begrüßung für neue Mitglieder. Im Text ersetzt der Bot `{name}`, `{server}` und `{anzahl}`.
- `/autorolle`: Rolle, die neue Mitglieder automatisch bekommen.
- `/rollenauswahl`: Nachricht mit bis zu fünf Knöpfen, über die man sich Rollen holt und wieder abgibt.
- `/verwarnen`, `/verwarnungen`, `/timeout`, `/kick`, `/bann`, `/entbannen`: Moderation. Kick und Bann fragen vorher nach.
- `/modlog`: Kanal, in dem die Moderation protokolliert wird.
- Soundbefehle wie `/aidaa` und `/uganda`: schicken einen ihrer Sounds als Sprachnachricht. Neue Befehle legst du in der Weboberfläche unter "Discord > Sounds" an, dort stellst du auch die Wartezeit pro Person ein. Ohne Auswahl kommt ein zufälliger Sound. Sounds lädst du in der Weboberfläche unter "Discord" hoch, sie gelten für alle Server. Wer den Befehl benutzen darf, stellst du in Discord unter "Servereinstellungen > Integrationen > Overwatch" ein.
- `/leeren`, `/langsam`, `/umfrage`, `/serverinfo`, `/nutzerinfo`, `/hilfe`

Einmal einrichten:

1. Auf jedem Server den Einladungslink aus der Weboberfläche ("Discord") noch einmal öffnen, damit der Bot die neuen Rechte bekommt.
2. In Discord unter "Servereinstellungen > Rollen" die Rolle des Bots über alle Rollen ziehen, die er vergeben oder moderieren soll.
3. Für Begrüßung und Auto-Rolle im Discord Developer Portal unter "Bot" den "Server Members Intent" einschalten und den Bot neu starten.

Rollen mit Moderationsrechten vergibt der Bot nie automatisch oder per Knopf.

## Funktionen pro Server

In der Weboberfläche unter "Discord > Funktionen pro Server" schaltest du Moderation, Begrüßung, Rollen, Umfragen und Sounds für jeden Server einzeln ein oder aus. Ausgeschaltete Befehle verschwinden dort. Auf einem neuen Server ist zuerst alles eingeschaltet.

## Mehrere Discord-Server

Alle Homelab-Befehle, Warnungen und die Live-Anzeige gibt es nur auf dem Heimserver. Alles unter "Discord-Funktionen" geht auf jedem Server. Den Heimserver wählst du in der Weboberfläche unter "Discord". Beim ersten Start nimmt der Bot den Server, auf dem er schon ist.

Dort steht auch der Link, um den Bot auf weitere Server einzuladen. Du brauchst auf dem Server das Recht "Server verwalten".

## Weboberfläche

Im Browser `http://IP-DES-PI:8080` öffnen. Sie zeigt Übersicht, Verlauf, Container und Bericht, schaltet Container, steuert den Bot in Discord und ändert Einstellungen.

- Das Passwort fragt `install-pi.sh` beim ersten Mal ab. Ändern: `cd ~/status-bot && .venv/bin/python web.py`, danach `sudo systemctl restart status-bot`. Dabei werden alle Geräte abgemeldet.
- Sie antwortet nur Geräten im Heimnetz und über Tailscale. Keine Portfreigabe im Router einrichten: Die Verbindung ist im Heimnetz nicht verschlüsselt.
- Nach fünf falschen Passwörtern ist das Gerät für fünf Minuten gesperrt.
- **Updates:** Der Bot sucht alle sechs Stunden auf GitHub nach einer neuen Version und meldet sie im Warnkanal. Installiert wird sie erst per Knopf unter "Einstellungen > Bot aktualisieren". Alternativ geht dort weiterhin eine ZIP-Datei.
- **Kaputte Updates:** Stürzt eine neue Version nach dem Einspielen mehrmals ab, kommt die vorherige von selbst zurück. Von Hand: `cp ~/status-bot/vorher/* ~/status-bot/ && rm -f ~/status-bot/update.json && sudo systemctl restart status-bot`
- **Fehler:** Unter "Protokoll" steht eine Liste technischer Fehler mit Details.
- **Sicherung:** Jede Nacht nach 3 Uhr legt der Bot eine Sicherung im Ordner `sicherungen` ab und behält die letzten sieben. Auf Wunsch kommt eine Kopie in einen zweiten Ordner, zum Beispiel auf einen USB-Stick. Discord-Token, Proxmox-Token, Wächter-Adresse und das Passwort der Weboberfläche sind nicht dabei.
- **USB-Stick:** `/status`, die Live-Anzeige und die Übersicht zeigen angeschlossene Sticks mit belegtem Platz und der letzten Sicherung. Fehlt der Stick, warnt der Bot im Warnkanal.
- **Neue SD-Karte:** Bot wie oben installieren, Discord-Token und, falls Proxmox eingerichtet war, auch `PROXMOX_TOKEN` eintragen (beide stehen absichtlich nicht in der Sicherung), dann unter "Einstellungen > Sicherung" die Sicherung wiederherstellen.
- **Raspberry Pi aktualisieren:** Der Pi sucht jeden Morgen selbst nach Updates. Installiert wird erst per Knopf unter "Einstellungen". Ist der Warnkanal eingestellt, meldet der Bot Sicherheitsupdates sofort und alle anderen höchstens einmal pro Woche.
- Ein Wechsel auf eine neue Hauptversion von Raspberry Pi OS geht darüber nicht. Dafür die SD-Karte neu schreiben.
- Neustart und Update fragen das Passwort noch einmal ab.
- Anderer Port: `WEB_PORT=8081` in die `.env` schreiben.

## Werte vom Proxmox-Server

Der Bot fragt die Werte über das Netzwerk beim Proxmox-Server ab, mit einem eigenen Zugang.

1. In der Proxmox-Shell nacheinander ausführen:

   ```
   pveum user add statusbot@pve
   pveum acl modify / --users statusbot@pve --roles PVEAuditor
   pveum user token add statusbot@pve bot --privsep 0
   ```

   Der letzte Befehl zeigt unter `value` den geheimen Schlüssel, und zwar nur dieses eine Mal.

2. Den Fingerabdruck des Zertifikats anzeigen:

   ```
   openssl s_client -connect localhost:8006 </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256
   ```

3. Die `.env` ausfüllen:

   ```
   PROXMOX_URL=https://IP-DES-SERVERS:8006
   PROXMOX_NODE=NAME-DES-SERVERS
   PROXMOX_TOKEN=statusbot@pve!bot=GEHEIMER-SCHLUESSEL
   PROXMOX_FINGERPRINT=AA:BB:CC:...
   ```

   Der Name des Servers steht in Proxmox links unter "Rechenzentrum".

4. Den Bot neu starten.

Wird das Zertifikat erneuert, ändert sich der Fingerabdruck. Dann meldet der Bot "Der Server antwortet nicht", und Schritt 2 ist noch einmal nötig.

## Warnungen anpassen

Diese Zeilen kannst du in die `.env` schreiben. Fehlen sie, gelten die Werte hier:

```
WARN_PLATTE=90
WARN_RAM=90
BERICHT_STUNDE=8
```

- Der Bot warnt erst, wenn ein Problem 3 Minuten besteht, beim Arbeitsspeicher 10 Minuten.
- Dienste wie Jellyfin prüft er nur, wenn sie in der `.env` bei `DIENSTE` stehen.
- Datenplatten sieht er nur, wenn sie in Proxmox unter "Rechenzentrum > Storage" eingetragen sind.
- Der Bericht richtet sich nach der Uhr des Rechners, auf dem der Bot läuft. Im Container stellst du die Zeitzone so ein: `timedatectl set-timezone Europe/Berlin`

## Neustart, Start und Stop erlauben

Mit den Schritten oben darf der Bot nur lesen. Damit er auch schalten darf, in der Proxmox-Shell ausführen:

```
pveum role add BotNeustart --privs "VM.PowerMgmt Sys.PowerMgmt"
pveum acl modify / --users statusbot@pve --roles BotNeustart
```

Damit kann der Zugang Container, VMs und den Server ein- und ausschalten, aber nichts löschen oder umbauen.

Container, die nach einem Server-Neustart von selbst wieder laufen sollen, brauchen in Proxmox unter "Optionen" die Einstellung "Beim Booten starten".

Wieder abschalten:

```
pveum acl delete / --users statusbot@pve --roles BotNeustart
```

## Backup erlauben

```
pveum role add BotBackup --privs "VM.Backup Datastore.AllocateSpace"
pveum acl modify / --users statusbot@pve --roles BotBackup
```

- Der Bot löscht selbst nie Backups. Dieses Recht würde es dem Zugang aber erlauben, deshalb die `.env` gut schützen.
- Mindestens ein Speicher muss in Proxmox unter "Rechenzentrum > Storage" den Inhalt "Backup" erlauben. Er sollte auf einer anderen Platte liegen als die Container.
- Gibt es mehrere, nimmt der Bot den mit dem meisten Platz. Fest einstellen: `BACKUP_SPEICHER=NAME` in der `.env`.
- Ordner, die vom Host in einen Container durchgereicht sind (zum Beispiel Filme), sind im Backup nicht enthalten.
- Alte Backups von `/backup` bleiben liegen und müssen von Hand gelöscht werden.

## Updates

Der Bot zeigt, was Proxmox selbst findet. Ohne Abo muss dafür in Proxmox unter "Updates > Repositories" das "No-Subscription"-Repository eingetragen und das "Enterprise"-Repository abgeschaltet sein. Meldet der Bot, dass Proxmox die Abfrage nicht erlaubt, ist die Proxmox-Version vermutlich älter: Früher war dafür ein weitreichendes Schreibrecht nötig, das der Bot nicht bekommen sollte.

## Ausfall-Wächter

Er meldet, wenn der Bot selbst weg ist, zum Beispiel bei Stromausfall oder ohne Internet. Der Bot schickt jede Minute ein Lebenszeichen an healthchecks.io. Bleibt es aus, kommt von dort eine Meldung.

1. Auf https://healthchecks.io ein kostenloses Konto anlegen und einen neuen Check erstellen.
2. Period auf 5 Minuten und Grace Time auf 5 Minuten stellen.
3. Unter "Integrations" Discord oder E-Mail als Empfänger einrichten.
4. Die Ping-Adresse des Checks in die `.env` schreiben: `WAECHTER_URL=https://hc-ping.com/...`
5. Den Bot neu starten.

Die Adresse geheim halten. Den Wächter erst einrichten, wenn der Bot dauerhaft läuft, sonst kommt jedes Mal eine Meldung, wenn der PC ausgeht.
