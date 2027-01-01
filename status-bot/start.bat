@echo off
cd /d "%~dp0"

if not exist .env (
    copy env-vorlage.txt .env >nul
    echo Gleich oeffnet sich der Editor. Trage dort deinen DISCORD_TOKEN ein,
    echo speichere mit Strg+S und komm in dieses Fenster zurueck.
    start "" notepad .env
    echo Erst wenn gespeichert ist, hier weitermachen.
    pause
)

if exist .venv\Scripts\python.exe goto installieren
echo Richte den Bot ein, das dauert beim ersten Mal etwas ...
py -3 -m venv .venv 2>nul
if not exist .venv\Scripts\python.exe python -m venv .venv 2>nul
if exist .venv\Scripts\python.exe goto installieren
echo.
echo Python wurde nicht gefunden. Bitte von python.org installieren
echo und diese Datei danach noch einmal starten.
pause
exit /b 1

:installieren
.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
    echo Die Installation hat nicht geklappt. Besteht eine Internetverbindung?
    pause
    exit /b 1
)

echo Bot startet. Zum Beenden dieses Fenster schliessen.
.venv\Scripts\python.exe bot.py
pause
