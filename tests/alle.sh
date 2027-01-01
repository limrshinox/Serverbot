#!/bin/bash
# Alle Tests: pip install -r status-bot/requirements.txt && bash tests/alle.sh
cd "$(dirname "$0")/.." || exit 1
fehler=0
for t in tests/test_*.py; do
    if PYTHONDONTWRITEBYTECODE=1 timeout 180 "${PYTHON:-python3}" "$t" > /tmp/test.log 2>&1; then echo "ok      $t"
    else echo "FEHLER  $t"; tail -15 /tmp/test.log; fehler=1; fi
done
exit $fehler
