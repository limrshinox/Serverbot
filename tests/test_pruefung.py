"""Nachweise für Fehler, die bei der Durchsicht vom 2. Januar 2027 gefunden wurden."""
import asyncio, json, os, sqlite3, ssl, subprocess, sys, tempfile, time, traceback
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock
from fassade import b
import aiohttp, discord
from aiohttp import web as W
import darstellung, kern, konfig, laufwerke, pve, ruecknahme, sicherung as si, ueberwachung, versionen, web as w
D=Path(tempfile.mkdtemp()); B=kern.bot
for n in ("MERKDATEI","WARNDATEI","HEIMDATEI","SERVERDATEI","BEFEHLSDATEI","UPDATEDATEI","VERLAUFDATEI"): setattr(konfig,n,D/f"{n}.x")
konfig.SOUNDORDNER=D/"sounds"
http=lambda s: NS(status=s,reason="x")

async def selbst_signiert():
    "Dienst mit eigenem Zertifikat (Proxmox, XPenology) gilt als erreichbar"
    subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-keyout",D/"k","-out",D/"c","-days","1","-subj","/CN=x"],check=True,capture_output=True)
    async def ok(r): return W.Response(text="ok")
    a=W.Application(); a.router.add_get("/",ok); r=W.AppRunner(a); await r.setup(); c=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); c.load_cert_chain(D/"c",D/"k"); await W.TCPSite(r,"127.0.0.1",8931,ssl_context=c).start()
    async with aiohttp.ClientSession() as s: assert await pve.dienst_laeuft(s,"https://127.0.0.1:8931/")
    await r.cleanup()

async def haengender_stick():
    "Ein hängendes Laufwerk blockiert nicht nach und nach alle Hintergrundarbeiter"
    alt,n=laufwerke.einlesen,[0]
    def lahm(): n[0]+=1; time.sleep(1.5); return laufwerke.Stand([])
    laufwerke.einlesen=lahm; aw=asyncio.wait_for; laufwerke.asyncio.wait_for=lambda c,t: aw(c,.02)
    try:
        for _ in range(40): await laufwerke.stand()
        t=time.time(); await asyncio.to_thread(lambda:0); dauer=time.time()-t
    finally: laufwerke.asyncio.wait_for=aw; laufwerke.einlesen=alt
    assert n[0]<=2 and dauer<.5,(n[0],dauer)
    await asyncio.sleep(1.6)

async def live_anzeige_ueberlebt():
    "Ein unerwarteter Fehler beendet die Live-Anzeige nicht für immer"
    B.live={"5":1}; alt=darstellung.baue_anzeige; darstellung.baue_anzeige=AsyncMock(side_effect=RuntimeError("unerwartet"))
    try: await kern.StatusBot.aktualisieren.coro(B)
    finally: darstellung.baue_anzeige=alt; B.live={}

async def stromausfall():
    "Wird der Strom beim Schreiben weg, bleibt die alte Datei ganz"
    B.heim_merken(11); B.live={"5":1}; B.speichern(); echt=Path.write_text
    def halb(self,t,*a,**k): echt(self,t[:len(t)//2],*a,**k); raise KeyboardInterrupt
    Path.write_text=halb
    try:
        for f in (lambda:B.heim_merken(22),B.speichern,B.warn.speichern):
            try: f()
            except KeyboardInterrupt: pass
    finally: Path.write_text=echt; B.live={}
    assert json.loads(konfig.HEIMDATEI.read_text())["id"] in (11,22) and json.loads(konfig.MERKDATEI.read_text())=={"5":1}

async def heimwechsel_mit_thread():
    "Nach einem Wechsel des Heimservers geht nichts mehr in Threads des alten"
    B.heim_id=11; B.live={"5":1,"77":2,"6":3}; B.warn.kanal=77; ch={5:NS(guild=NS(id=11)),6:NS(guild=NS(id=22))}
    g=B.get_channel; B.get_channel=lambda i: ch.get(i); an=B.befehle_anmelden; B.befehle_anmelden=AsyncMock()
    try: await B.heim_setzen(22); assert B.live=={"6":3} and B.warn.kanal is None,(B.live,B.warn.kanal)
    finally: B.get_channel=g; B.befehle_anmelden=an; B.live={}; B.warn.kanal=None

async def update_bestaetigung_zuerst():
    "Bremst Discord beim Anmelden, gilt das Update trotzdem nach einer Minute als gut"
    konfig.UPDATEDATEI.write_text('{"starts":1}'); sync=asyncio.Event(); an,best=B.befehle_anmelden,versionen.update_bestaetigen
    B.befehle_anmelden=sync.wait; versionen.update_bestaetigen=AsyncMock(); B.gemeldet=False; B.heim_id=11; T=type(B); T.guilds=property(lambda s:[]); T.application_id=5
    t=asyncio.create_task(B.on_ready()); await asyncio.sleep(.05)
    try: assert versionen.update_bestaetigen.call_count==1
    finally: sync.set(); await t; B.befehle_anmelden=an; versionen.update_bestaetigen=best; konfig.UPDATEDATEI.unlink(missing_ok=True)

async def discord_sperre_kein_absturz():
    "Weist Discord den Bot vorübergehend ab (429), zählt das nicht als kaputtes Update"
    import bot; bot.time=NS(sleep=lambda s:None)
    konfig.UPDATEDATEI.write_text('{"starts":0,"dateien":[]}'); r=B.run; B.run=MagicMock(side_effect=discord.HTTPException(http(429),"langsam")); konfig.TOKEN="x"
    try: bot.main()
    except (SystemExit,discord.HTTPException): pass
    finally: B.run=r
    try: assert json.loads(konfig.UPDATEDATEI.read_text())["starts"]==0
    finally: konfig.UPDATEDATEI.unlink(missing_ok=True)

async def umfrage_nur_mit_recht():
    "Wer keine Umfragen erstellen darf, kann es auch nicht über den Bot"
    i=MagicMock(); i.permissions=discord.Permissions(send_messages=True); i.response.send_message=AsyncMock(); await b.umfrage.callback(i,"?","a","b")
    assert "poll" not in i.response.send_message.call_args.kwargs

async def everyone_gesperrt():
    "Der Bot pingt nie @everyone, auch nicht mit Adminrechten"
    assert B.allowed_mentions is not None and B.allowed_mentions.everyone is False

async def lange_neuigkeiten():
    "Eine lange Liste mit Neuigkeiten sprengt die Discord-Nachricht nicht"
    c=MagicMock(); c.send=AsyncMock(); gp,nv,ih=B.get_partial_messageable,versionen.neue_version_suchen,B.ist_daheim
    B.get_partial_messageable=lambda i:c; B.ist_daheim=lambda k:True; B.warn.kanal=5; versionen.neue_version_suchen=AsyncMock(return_value={"version":"9","neu":["x"*300]*20})
    try: await kern.StatusBot.version_melden.coro(B); assert len(c.send.call_args.args[0])<=2000
    finally: B.get_partial_messageable=gp; versionen.neue_version_suchen=nv; B.ist_daheim=ih; B.warn.kanal=None

async def falscher_port():
    "Ein unmöglicher Port schaltet nur die Weboberfläche ab, nicht den Bot"
    w.PASSWORTDATEI=D/"web.json"; w.passwort_speichern("geheim-geheim"); assert await w.starten(99999) is None

async def kaputte_warndatei():
    "Eine unbrauchbare Datei verhindert nicht den Start"
    konfig.WARNDATEI.write_text("[]"); ueberwachung.Warnungen().laden(); konfig.WARNDATEI.unlink()

async def proxmox_nur_verschluesselt():
    "Der Proxmox-Schlüssel geht nie unverschlüsselt über das Netz"
    p=konfig.proxmox_problem; f="AB:"*31+"AB"
    assert p("","","","") is None and p("https://x:8006","a","b",f) is None
    assert "https" in p("http://x:8006","a","b",f) and p("https://x","a","",f) and p("https://x","a","b","zz")

async def proxmox_unvollstaendig():
    "Nach dem Wiederherstellen fehlt der Proxmox-Schlüssel, Bot und Seite starten trotzdem"
    o=D/"frisch"; o.mkdir(); (o/"konfig.py").write_text(Path(konfig.__file__).read_text()); (o/".env").write_text("DISCORD_TOKEN='x'\nPROXMOX_URL='https://1.2.3.4:8006'\nPROXMOX_NODE='pve'\n")
    a=subprocess.run([sys.executable,"-c","import konfig; print(repr(konfig.PVE_URL), konfig.PVE_PROBLEM)"],cwd=o,capture_output=True,text=True).stdout; assert a.startswith("'' Für Proxmox"),a

async def kaputte_datenbank():
    "Wiederherstellen geht auch, wenn die jetzige Datenbank kaputt ist"
    O=D/"k2"; O.mkdir(); si.ORDNER=O; konfig.VERLAUFDATEI=O/"verlauf.db"; (O/".env").write_text("")
    b.protokoll("gut","gesichert"); z=si.erstellen(); (O/"verlauf.db").write_bytes(b"Muell"*2000)
    si.einspielen(si.lesen(z),w.env_aendern,w.sauber); assert [x[2] for x in b.protokoll_lesen()]==["gesichert"]

async def voller_stick():
    "Ein voller Stick behält keine halben Dateien"
    O=D/"voll"; O.mkdir(); echt=os.replace; os.replace=MagicMock(side_effect=OSError("voll"))
    try: si.ablegen(O,b"x"); assert 0
    except OSError: pass
    finally: os.replace=echt
    assert not list(O.iterdir())

async def falsche_sicherung():
    "Eine Sicherung mit falschem Aufbau wird abgelehnt"
    import io, zipfile
    p=io.BytesIO()
    with zipfile.ZipFile(p,"w") as z: z.writestr("overwatch.json",'{"art":"sicherung"}'); z.writestr("server.json","[]")
    try: si.lesen(p.getvalue()); assert 0,"angenommen"
    except ValueError: pass

async def wiederherstellen_bei_laufendem_bot():
    "Beim Wiederherstellen bleibt die Datenbank heil, auch wenn sie gerade offen ist"
    O=D/"r"; O.mkdir(); si.ORDNER=O; konfig.VERLAUFDATEI=O/"verlauf.db"; (O/".env").write_text("")
    b.protokoll("gut","gesichert"); z=si.erstellen(); b.protokoll("gut","spaeter"); offen=sqlite3.connect(O/"verlauf.db"); offen.execute("select count(*) from ereignisse").fetchone()
    si.einspielen(si.lesen(z),w.env_aendern,w.sauber)
    offen.execute("insert into ereignisse values(1,'gut','vom offenen Zugriff')"); offen.commit(); offen.close()
    texte=[x[2] for x in b.protokoll_lesen()]; assert "gesichert" in texte and "spaeter" not in texte and "vom offenen Zugriff" in texte,texte

async def main():
    schlecht=0
    for f in (selbst_signiert,haengender_stick,live_anzeige_ueberlebt,stromausfall,heimwechsel_mit_thread,update_bestaetigung_zuerst,discord_sperre_kein_absturz,umfrage_nur_mit_recht,everyone_gesperrt,lange_neuigkeiten,falscher_port,kaputte_warndatei,proxmox_nur_verschluesselt,proxmox_unvollstaendig,wiederherstellen_bei_laufendem_bot,kaputte_datenbank,voller_stick,falsche_sicherung):
        try: await f(); print("ok     ",f.__doc__)
        except Exception as x: schlecht+=1; print("FEHLER ",f.__doc__,"|",type(x).__name__,str(x)[:90])
    if schlecht: sys.exit(f"{schlecht} Fehler")
    print("PRUEFUNG OK")
asyncio.run(main())
