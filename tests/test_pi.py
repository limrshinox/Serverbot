import asyncio, os, sys, tempfile, json, time, subprocess
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

from fassade import b
D=Path(tempfile.mkdtemp())
# Skript aus dem Installer ziehen und mit Attrappen laufen lassen
s=open(str(__import__("pathlib").Path(__file__).resolve().parent.parent)+"/status-bot/install-pi.sh").read(); sk=s.split("<<'EOF'\n",1)[1].split("\nEOF\n",1)[0].replace("/var/lib/overwatch",str(D/"lib"))
(D/"ow").write_text(sk); f=D/"bin"; f.mkdir()
(f/"apt-get").write_text('#!/bin/bash\necho "apt-get $*"; [[ -n "$KAPUTT" && "$*" == *"$KAPUTT"* ]] && { echo "E: kaputt"; exit 100; }; exit 0\n'); (f/"dpkg").write_text('#!/bin/bash\necho "dpkg $*"\n')
for x in f.iterdir(): x.chmod(0o755)
def lauf(a,**e):
    c=subprocess.run(["bash",str(D/"ow"),a],env={**os.environ,"PATH":f"{f}:{os.environ['PATH']}",**e}).returncode
    return c,json.loads((D/"lib/ergebnis.json").read_text()),(D/"lib/protokoll").read_text()
print(lauf("installieren")); assert lauf("pruefen")[1]["ok"]
c,e,p=lauf("installieren",KAPUTT=" upgrade"); assert c==100 and not e["ok"] and "kaputt" in p
c,e,p=lauf("installieren",KAPUTT=" update"); assert not e["ok"] and " upgrade" not in p
assert subprocess.run(["bash",str(D/"ow"),"boese"]).returncode==2
class _N:  # nie lesbar, Schreiben geht in eine Wegwerfdatei
    name = "befehle.json"
    def read_text(self, **k): raise OSError
    def with_name(self, n): import tempfile, pathlib; return pathlib.Path(tempfile.mkdtemp()) / n
    def __fspath__(self): import tempfile; return tempfile.mkdtemp() + "/x"
b.BEFEHLSDATEI=_N()
async def main():
    b.bot.heim_id=1
    b.VERLAUFDATEI=D/"v.db"; b.WARNDATEI=D/"w.json"; b.PI_ORDNER=D/"lib"
    (f/"apt").write_text('''#!/bin/bash
cat <<X
Listing...
bash/stable 5.2.37-2 arm64 [upgradable from: 5.2.37-1]
libssl3t64/stable-security 3.5.4-1~deb13u2 arm64 [upgradable from: 3.5.4-1~deb13u1]
raspi-firmware/stable 1:1.20251008-1 all [upgradable from: 1:1.20250915-1]
X
'''); (f/"apt").chmod(0o755); alt=os.environ["PATH"]; os.environ["PATH"]=f"{f}:{alt}"
    pk=await b.pi_pakete(); print(pk, b.anzahl_updates(pk)); assert len(pk)==3 and pk[0].name=="libssl3t64"
    # Neustart noetig
    M=[ "6.12.47+rpt-rpi-2712","6.12.62+rpt-rpi-2712","6.18.1+rpt-rpi-v8"]
    def test(l,ms):
        P=b.Path
        class F:
            def __init__(s,p): s.p=p
            def exists(s): return False
            def iterdir(s): return [NS(name=m) for m in ms]
        b.Path=F; u=b.os.uname; b.os.uname=lambda: NS(release=l)
        try: return b.pi_neustart_noetig()
        finally: b.Path=P; b.os.uname=u
    assert test(M[0],M) and not test(M[1],M) and not test("6.12.9-generic",M)
    # Meldung
    ch=MagicMock(); ch.send=AsyncMock(); b.bot.get_partial_messageable=lambda i:ch; b.BERICHT_STUNDE=0; w=b.bot.warn; m=lambda: b.StatusBot.pi_updates_melden.coro(b.bot)
    await m(); assert not ch.send.await_count
    w.kanal=5; await m(); await m(); assert ch.send.await_count==1; print(ch.send.call_args.args[0])
    (f/"apt").write_text((f/"apt").read_text().replace("deb13u2","deb13u3")); await m(); assert ch.send.await_count==2
    n=b.Warnungen(); n.laden(); assert n.pi_sicherheit and n.pi_gemeldet
    b.BERICHT_STUNDE=24; w.pi_gemeldet=0; await m(); assert ch.send.await_count==2
    b.bot.pi_stand=1; b.bot.pi_ergebnis_protokollieren(); b.bot.pi_ergebnis_protokollieren(); assert [x[2] for x in b.protokoll_lesen()]==["Pi-Updates sind fehlgeschlagen"]
    os.environ["PATH"]=alt
    print("PI OK")
asyncio.run(main())
