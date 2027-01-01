import asyncio, io, json, os, shutil, sqlite3, subprocess, sys, tempfile, zipfile
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock
SRC=Path(str(__import__("pathlib").Path(__file__).resolve().parent.parent/"status-bot"))
sys.path.insert(0,str(__import__("pathlib").Path(__file__).resolve().parent.parent/"status-bot"))
import discord, bot as b, sicherung as si, web as w
D=Path(tempfile.mkdtemp())
# ---- Sicherung hin und zurueck
A=D/"a"; (A/"sounds").mkdir(parents=True); si.ORDNER=A; b.VERLAUFDATEI=A/"verlauf.db"
(A/".env").write_text("DISCORD_TOKEN=GEHEIM1\nPROXMOX_TOKEN=GEHEIM2\nWAECHTER_URL=https://hc-ping.com/GEHEIM3\nSERVER_NAME='Mein Server'\nDIENSTE='Jellyfin=http://x; Y=http://y'\n"); (A/"web.json").write_text('{"hash":"GEHEIM4"}')
(A/"server.json").write_text('{"1":{"autorolle":5}}'); (A/"sounds/liste.json").write_text("[]"); (A/"sounds/0123456789ab.ogg").write_bytes(b"OggS123"); b.protokoll("gut","hallo"); b.verwarnung_eintragen(1,2,"x","laut"); b.hinweis("Fehler mit Pfad")
z=si.erstellen(); namen=zipfile.ZipFile(io.BytesIO(z)).namelist(); print(namen)
alles=b"".join(zipfile.ZipFile(io.BytesIO(z)).read(n) for n in namen); assert b"GEHEIM" not in alles and "web.json" not in namen and ".env" not in namen and b"Fehler mit Pfad" not in alles
B2=D/"b"; (B2/"sounds").mkdir(parents=True); si.ORDNER=B2; (B2/".env").write_text("DISCORD_TOKEN=NEU\n"); (B2/"sounds/ffffffffffff.ogg").write_bytes(b"OggSalt")
si.einspielen(si.lesen(z),w.env_aendern,w.sauber)
e=(B2/".env").read_text(); assert "DISCORD_TOKEN=NEU" in e and "Mein Server" in e and sorted(p.name for p in (B2/"sounds").iterdir())==["0123456789ab.ogg","liste.json"] and sqlite3.connect(B2/"verlauf.db").execute("select grund from verwarnungen").fetchone()==("laut",)
b.VERLAUFDATEI=B2/"verlauf.db"; assert b.fehler_lesen()==[] and list((B2/"sicherungen").glob("overwatch-vorher-*"))
def packe(**d):
    o=io.BytesIO()
    with zipfile.ZipFile(o,"w") as q:
        for n,x in {"overwatch.json":'{"art":"sicherung"}',**d}.items(): q.writestr(n,x)
    return o.getvalue()
assert set(si.lesen(packe(**{"../boese.py":"x",".env":"DISCORD_TOKEN=x","web.json":"{}","bot.py":"x","sounds/../../x.ogg":"x","heim.json":"{}"})))=={"heim.json"}
t=D/"t.db"; q=sqlite3.connect(t); q.execute("create table werte(a)"); q.execute("create trigger x after insert on werte begin delete from werte; end"); q.commit(); q.close()
for schlecht in (b"x",packe(**{"overwatch.json":"{}"}),packe(**{"heim.json":"{"}),packe(**{"sounds/0123456789ab.ogg":"MZ"}),packe(**{"verlauf.db":"quatsch"}),packe(**{"verlauf.db":t.read_bytes()})):
    try: si.lesen(schlecht); assert 0
    except ValueError as x: print("  ",x)
d=si.lesen(packe(**{"einstellungen.json":json.dumps({"DISCORD_TOKEN":"BOESE","SERVER_NAME":"a'\nDISCORD_TOKEN=x"})}))
try: si.einspielen(d,w.env_aendern,w.sauber); assert 0
except ValueError: assert "BOESE" not in (B2/".env").read_text()
for i in range(9): (B2/"sicherungen"/f"overwatch-auto-2020-01-0{i+1}-000000.zip").write_text("x")
w.env_aendern(B2/".env",{"SICHERUNG_ORDNER":str(D/"stick")})
try: si.automatisch(); assert 0
except ValueError as x: print("  ",x)
(D/"stick").mkdir(); si.automatisch(); assert len(list((B2/"sicherungen").glob("overwatch-auto-*")))==7 and len(list((D/"stick").iterdir()))==1 and oct(next((D/"stick").iterdir()).stat().st_mode)[-3:]=="600" and si.letzte_automatische()>1e9
# ---- Absturz nach Update: echte Programmstarts
L=D/"pi"; shutil.copytree(SRC,L,ignore=shutil.ignore_patterns("__pycache__")); gut=(L/"bot.py").read_bytes(); (L/"vorher").mkdir(); (L/"vorher/bot.py").write_bytes(gut+b"# ALT\n")
(L/"bot.py").write_bytes(gut.replace(b"        bot.run(TOKEN)\n",b"        raise RuntimeError('kaputt')\n")); (L/"update.json").write_text('{"starts":0,"dateien":["bot.py","web.py"]}')
start=lambda: subprocess.run([sys.executable,"-B","bot.py"],cwd=L,env={**os.environ,"DISCORD_TOKEN":"x"},capture_output=True,text=True,timeout=60)
for i in range(3): r=start(); assert "kaputt" in r.stderr and not (L/"bot.py").read_bytes().endswith(b"# ALT\n")
r=start(); print("  ",r.stderr.strip()); assert (L/"bot.py").read_bytes().endswith(b"# ALT\n") and not (L/"update.json").exists()
(L/"bot.py").write_bytes(gut.replace(b"        bot.run(TOKEN)\n",b"        raise aiohttp.ClientConnectionError('kein netz')\n")); (L/"update.json").write_text('{"starts":0,"dateien":["bot.py"]}')
for i in range(6): r=start()
assert "nicht erreichbar" in r.stderr and (L/"update.json").exists()
async def main():
    b.BEFEHLSDATEI=D/"bef.json"; b.UPDATEDATEI=D/"u.json"; B=b.bot; B.tree.sync=AsyncMock(); O=discord.Object
    # nur bei Aenderung anmelden
    assert await b.anmelden() and not await b.anmelden() and B.tree.sync.await_count==1; assert await b.anmelden(None,True)
    B.tree.add_command(b.sound_befehl("neuer")); assert await b.anmelden() and not await b.anmelden(); assert await b.anmelden(O(5)) and not await b.anmelden(O(5)) 
    B.tree.remove_command("neuer"); B.tree.sync=AsyncMock(side_effect=discord.HTTPException(NS(status=500,reason="x"),"n"))
    try: await b.anmelden(); assert 0
    except discord.HTTPException: pass
    B.tree.sync=AsyncMock(); assert await b.anmelden()
    # Fehler im Befehl
    b.TOKEN="GEHEIMTOKEN"; i=MagicMock(); i.type=discord.InteractionType.application_command; i.data={"name":"status"}; i.response.is_done=lambda:False; i.response.send_message=AsyncMock(); i.followup.send=AsyncMock()
    try: raise ValueError("bumm GEHEIMTOKEN")
    except ValueError as x: err=discord.app_commands.CommandInvokeError(b.status,x)
    await B.tree.on_error(i,err); f=b.fehler_lesen()[0]; print("  ",f["text"]); assert "schiefgegangen" in i.response.send_message.call_args.args[0] and "ValueError" in f["spur"] and "GEHEIMTOKEN" not in json.dumps(f)
    await B.tree.on_error(i,discord.app_commands.CheckFailure()); assert i.response.send_message.await_count==1
    i.response.is_done=lambda:True; await b.Ansicht().on_error(i,ValueError("knopf"),NS(label="Ja")); i.followup.send.assert_awaited()
    i.guild.get_role=MagicMock(side_effect=RuntimeError("rolle")); await b.RollenKnopf(5).callback(i); assert "Rollenknopf" in b.fehler_lesen()[0]["text"]
    import logging; h=b.FehlerSammler(logging.WARNING); l=logging.getLogger("dt"); l.addHandler(h); l.propagate=False; [l.warning("We are being rate limited. Retrying in %.2f seconds.",x) for x in (1.25,33.5)]; f=b.fehler_lesen()[0]; print("  ",f["text"],f["anzahl"]); assert f["anzahl"]==2
    for n in range(130): b.hinweis(f"f{n}")
    assert len(b.fehler_lesen())==100
    # Update bewaehrt
    b.UPDATEDATEI.write_text('{"starts":1}'); s0=asyncio.sleep; b.asyncio.sleep=lambda t:s0(0); await b.update_bestaetigen(); b.asyncio.sleep=s0; assert not b.UPDATEDATEI.exists()
    for v in ("1.1;x","","1..2","a"): 
        try: b.version_zahl(v); assert 0
        except ValueError: pass
    assert b.version_zahl("1.10")>b.version_zahl("1.9")
    # Version melden
    ch=MagicMock(); ch.send=AsyncMock(); B.get_partial_messageable=lambda i:ch; B.warn=b.Warnungen(); b.WARNDATEI=D/"w.json"; B.warn.kanal=5; B.ist_daheim=lambda k:True; b.neue_version_suchen=AsyncMock(return_value={"version":"9.9","neu":["A","B"]})
    await b.StatusBot.version_melden.coro(B); await b.StatusBot.version_melden.coro(B); assert ch.send.await_count==1; print(ch.send.call_args.args[0])
    print("SICHER OK")
asyncio.run(main())
