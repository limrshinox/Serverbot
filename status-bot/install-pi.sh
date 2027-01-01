#!/bin/bash
# Richtet den Bot auf dem Raspberry Pi (oder einem Debian-Container) als Dienst ein.
# Aufruf im Ordner des Bots: bash install-pi.sh
# Nach einem Update der Dateien einfach noch einmal aufrufen.
set -e
cd "$(dirname "$(readlink -f "$0")")"
ORDNER="$PWD"
BENUTZER="$(id -un)"
SUDO=""
[ "$(id -u)" -eq 0 ] || SUDO="sudo"

case "$ORDNER" in
    *[[:space:]]*) echo "Der Ordnerpfad darf keine Leerzeichen enthalten: $ORDNER"; exit 1 ;;
esac

echo "Installiere Python ..."
$SUDO apt-get update -qq
$SUDO apt-get install -y -qq python3 python3-venv nano

if [ ! -f .env ]; then
    cp env-vorlage.txt .env
    echo "Gleich öffnet sich der Editor. Trage den DISCORD_TOKEN und die PROXMOX-Zeilen ein."
    echo "Speichern: Strg+O, Enter. Schließen: Strg+X."
    read -rp "Weiter mit Enter ..."
    nano .env
fi
sed -i 's/\r$//' .env
chmod 600 .env   # nur dein Benutzer darf den Token lesen
if ! grep -qE '^DISCORD_TOKEN=.+' .env; then
    echo "In der .env fehlt der DISCORD_TOKEN. Bearbeiten mit: nano .env"
    exit 1
fi

echo "Richte den Bot ein, das dauert auf dem Pi ein paar Minuten ..."
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt

# Passwort für die Weboberfläche, nur beim ersten Mal
if [ ! -f web.json ]; then
    echo
    .venv/bin/python web.py
    echo
fi

$SUDO tee /etc/systemd/system/status-bot.service >/dev/null <<EOF
[Unit]
Description=Discord Status-Bot
Wants=network-online.target
After=network-online.target

[Service]
User=$BENUTZER
WorkingDirectory=$ORDNER
Environment=PYTHONUNBUFFERED=1
ExecStart=$ORDNER/.venv/bin/python $ORDNER/bot.py
Restart=always
RestartSec=15

[Install]
WantedBy=multi-user.target
EOF
# Updates für den Pi laufen als eigener Dienst. So brechen sie nicht ab, wenn der Bot neu startet.
# Das Skript gehört root, damit der Bot nur diese festen Aufgaben auslösen kann.
$SUDO tee /usr/local/sbin/overwatch-update >/dev/null <<'EOF'
#!/bin/bash
# Aufruf: overwatch-update pruefen|installieren
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l LC_ALL=C
ZIEL=/var/lib/overwatch
mkdir -p "$ZIEL" && chmod 755 "$ZIEL"
APT=(apt-get -q -o DPkg::Lock::Timeout=600)

pruefen() { "${APT[@]}" -o APT::Update::Error-Mode=any update; }
installieren() {
    # upgrade entfernt nie Programme, geänderte Einstellungen bleiben erhalten
    dpkg --force-confdef --force-confold --configure -a &&
        "${APT[@]}" -y --with-new-pkgs -o Dpkg::Options::=--force-confdef \
            -o Dpkg::Options::=--force-confold upgrade &&
        "${APT[@]}" clean
}

case "$1" in
    pruefen) pruefen > "$ZIEL/protokoll" 2>&1 ;;
    installieren) { pruefen && installieren; } > "$ZIEL/protokoll" 2>&1 ;;
    *) exit 2 ;;
esac
CODE=$?
chmod 644 "$ZIEL/protokoll"
printf '{"zeit": %s, "aktion": "%s", "ok": %s}\n' "$(date +%s)" "$1" \
    "$([ $CODE -eq 0 ] && echo true || echo false)" > "$ZIEL/ergebnis.neu"
chmod 644 "$ZIEL/ergebnis.neu"
mv "$ZIEL/ergebnis.neu" "$ZIEL/ergebnis.json"
exit $CODE
EOF
$SUDO chown root:root /usr/local/sbin/overwatch-update
$SUDO chmod 755 /usr/local/sbin/overwatch-update

for AUFGABE in pruefen installieren; do
    $SUDO tee /etc/systemd/system/overwatch-$AUFGABE.service >/dev/null <<EOF
[Unit]
Description=Overwatch: Pi-Updates $AUFGABE
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/overwatch-update $AUFGABE
EOF
done
$SUDO tee /etc/systemd/system/overwatch-pruefen.timer >/dev/null <<EOF
[Unit]
Description=Overwatch: jeden Tag nach Pi-Updates suchen

[Timer]
OnCalendar=*-*-* 05:00
RandomizedDelaySec=1h
Persistent=true

[Install]
WantedBy=timers.target
EOF

# Der Bot darf genau diese drei Befehle mit erhöhten Rechten ausführen, sonst nichts
if [ "$BENUTZER" != root ]; then
    REGEL="$(mktemp)"
    for BEFEHL in "reboot" "start --no-block overwatch-pruefen.service" "start --no-block overwatch-installieren.service"; do
        echo "$BENUTZER ALL=(root) NOPASSWD: /usr/bin/systemctl $BEFEHL"
    done > "$REGEL"
    if $SUDO visudo -cqf "$REGEL"; then
        $SUDO install -m 0440 -o root -g root "$REGEL" /etc/sudoers.d/status-bot
    fi
    rm -f "$REGEL"
fi

$SUDO systemctl daemon-reload
$SUDO systemctl enable -q status-bot
$SUDO systemctl enable -q --now overwatch-pruefen.timer
$SUDO systemctl start --no-block overwatch-pruefen.service
$SUDO systemctl restart status-bot

echo
echo "Fertig. Der Bot läuft jetzt und startet nach jedem Neustart von selbst."
PORT="$(sed -nE "s/^WEB_PORT=[^0-9]*([0-9]+).*/\1/p" .env | tail -n 1)"
echo "Weboberfläche: http://$(hostname -I | cut -d" " -f1):${PORT:-8080}"
echo "Meldungen ansehen: journalctl -u status-bot -f   (beenden mit Strg+C)"
