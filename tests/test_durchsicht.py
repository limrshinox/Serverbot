"""Funde der unabhängigen Durchsicht von Version 1.4. Jeder Test schlug vor der Behebung fehl."""
import asyncio, json, os, shutil, sqlite3, subprocess, sys, tempfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock
from fassade import b
import aiohttp, discord
from aiohttp import web as W
import darstellung, datenbank, homelab, kern, konfig, laufwerke, pve, sicherung as si, ueberwachung, web as w
SRC=Path(konfig.__file__).parent; D=Path(tempfile.mkdtemp()); B=kern.bot; P=discord.Permissions
for n in ("MERKDATEI","WARNDATEI","HEIMDATEI","SERVERDATEI","BEFEHLSDATEI","UPDATEDATEI"): setattr(konfig,n,D/f"{n}.json")
konfig.SOUNDORDNER=D/"sounds"; konfig.VERLAUFDATEI=D/"verlauf.db"

def ordner(name,env=""):
    "Ein frischer Bot-Ordner, den Sicherung und Datenbank benutzen"
    o=D/name; o.mkdir(); (o/".env").write_text(env); si.ORDNER=o; konfig.VERLAUFDATEI=o/"verlauf.db"; return o
def fehlertexte(): return " ".join(f["text"] for f in datenbank.fehler_lesen())

async def proxmox_kein_falsches_gruen():
    "1  Ohne gültige Proxmox-Angaben zeigt der Bot nicht die Werte des Pi als Server"
    konfig.PVE_PROBLEM="Schlüssel fehlt"
    try: a=await darstellung.baue_anzeige(None)
    finally: konfig.PVE_PROBLEM=None
    assert "🟢" not in a.title and "Schlüssel fehlt" in a.description,(a.title,a.description)

async def proxmox_keine_entwarnung():
    "1b Ohne gültige Proxmox-Angaben gibt es keine falsche Entwarnung, sondern einen Hinweis"
    konfig.PVE_PROBLEM="Schlüssel fehlt"; x=ueberwachung.Warnungen(); x.aktiv={"server"}
    try:
        for _ in range(4): await ueberwachung.pruefe_werte(None,x)
    finally: konfig.PVE_PROBLEM=None
    assert not any("wieder da" in t and "Server" in t for t in x.offen) and "server" in x.aktiv and any("Schlüssel fehlt" in t for t in x.offen),x.offen

async def ueberwachen(bericht):
    alt=(konfig.PVE_URL,konfig.BERICHT_STUNDE,ueberwachung.pruefe_werte,B.get_partial_messageable,B.ist_daheim,B.morgenbericht); gesendet=[]
    async def send(text=None,**k): gesendet.append(text)
    konfig.PVE_URL="https://x"; konfig.BERICHT_STUNDE=0; ueberwachung.pruefe_werte=AsyncMock(); B.get_partial_messageable=lambda i:NS(send=send); B.ist_daheim=lambda k:True; B.morgenbericht=bericht
    B.warn.kanal=5; B.warn.letzter_bericht=0; B.warn.offen=["⚠️ Jellyfin antwortet nicht."]
    try:
        for _ in range(5): await kern.StatusBot.ueberwachen.coro(B)
    finally:
        konfig.PVE_URL,konfig.BERICHT_STUNDE,ueberwachung.pruefe_werte,B.get_partial_messageable,B.ist_daheim,_=alt; del B.morgenbericht; B.warn.kanal=None; B.warn.offen=[]
    return gesendet
async def bericht_blockiert_nicht():
    "2  Scheitert der Morgenbericht, kommen Warnungen trotzdem an, und er hämmert nicht"
    m=AsyncMock(side_effect=RuntimeError("403")); g=await ueberwachen(m); assert len(g)==1 and "Jellyfin" in g[0],g; assert m.call_count==1,m.call_count
async def einbetten_hinweis():
    "2b Beim Einschalten sagt der Bot, wenn er keine Berichte schicken darf"
    k=MagicMock(id=5); k.send=AsyncMock(); k.permissions_for=lambda m:P(view_channel=True,send_messages=True); konfig.PVE_URL="https://x"
    try: await homelab.warnungen_einschalten(k,"test")
    finally: konfig.PVE_URL=""; B.warn.kanal=None
    assert "Links einbetten" in k.send.call_args.args[0]

async def stick_fehlt_trotz_ordner():
    "3  Liegt am Ort des Sticks nur noch ein leerer Ordner, gilt der Stick als fehlend"
    shm=Path(tempfile.mkdtemp(dir="/dev/shm")); o=ordner("stick"); assert shm.stat().st_dev!=o.stat().st_dev
    alt=konfig.ORDNER; konfig.ORDNER=o; W_=w.Web.__new__(w.Web); W_.env_sperre=asyncio.Lock()
    ort=o/"ort"; ort.symlink_to(shm)
    try:
        r=await W_.sicherung_ordner(anfrage({"ordner":str(ort)})); assert r.status==200,r.text
        assert not laufwerke.einlesen().fehlt; ort.unlink(); ort.mkdir()  # abgezogen, der Ordner bleibt
        assert laufwerke.einlesen().fehlt
        try: si.automatisch()
        except ValueError: pass
        assert not list(ort.iterdir()),"Sicherung landete auf der SD-Karte"
    finally: konfig.ORDNER=alt; shutil.rmtree(shm)
def anfrage(daten): return NS(json=AsyncMock(return_value=daten),remote="127.0.0.1")

async def heile_datenbank_bleibt():
    "4  Ist nur die Platte voll, wird eine heile Datenbank beim Wiederherstellen nicht beiseitegelegt"
    o=ordner("voll4"); b.protokoll("gut","wichtig"); z=si.lesen(si.erstellen()); echt=si.erstellen
    def voll(mit_verlauf=True):  # nur der Verlauf ist betroffen
        if mit_verlauf: raise sqlite3.OperationalError("database or disk is full")
        return echt(mit_verlauf=False)
    si.erstellen=voll
    try: si.einspielen(z,w.env_aendern,w.sauber)
    except ValueError: pass
    finally: si.erstellen=echt
    assert not (o/"verlauf-kaputt.db").exists() and "wichtig" in [x[2] for x in b.protokoll_lesen()]
async def erst_datenbank():
    "4b Klappt das Übertragen der Datenbank nicht, bleiben auch die Einstellungen unverändert"
    o=ordner("erst4","SERVER_NAME='Alt'\n"); b.protokoll("gut","x"); z=si.lesen(si.erstellen()); w.env_aendern(o/".env",{"SERVER_NAME":"Neu"}); echt=si.db_einspielen
    def nein(i): raise sqlite3.OperationalError("database is locked")
    si.db_einspielen=nein
    try: si.einspielen(z,w.env_aendern,w.sauber)
    except (ValueError,sqlite3.Error): pass
    finally: si.db_einspielen=echt
    assert si.env_lesen()["SERVER_NAME"]=="Neu"

async def umfrage_ohne_schreibrecht():
    "5  Wer im Kanal nicht schreiben darf, kann dort auch keine Umfrage posten"
    async def geht(kanal,**r):
        i=MagicMock(); i.channel=kanal; i.permissions=P(send_polls=True,**r); i.response.send_message=AsyncMock(); await b.umfrage.callback(i,"?","a","b"); return "poll" in i.response.send_message.call_args.kwargs
    thread=MagicMock(spec=discord.Thread)
    assert not await geht(MagicMock()) and await geht(MagicMock(),send_messages=True)
    assert await geht(thread,send_messages_in_threads=True) and not await geht(thread,send_messages=True)

async def ruecknahme_unabhaengig():
    "6  Die Rücknahme läuft auch mit der konfig.py aus Version 1.3 zu Ende"
    o=D/"rueck"; (o/"vorher").mkdir(parents=True)
    for n in ("ruecknahme.py","datenbank.py","konfig.py"): shutil.copy(SRC/n,o/n)
    t=(o/"konfig.py").read_text().replace("def schreiben(","def gibt_es_nicht("); assert t!=(SRC/"konfig.py").read_text(); (o/"konfig.py").write_text(t)
    (o/"vorher"/"bot.py").write_text("alt"); (o/"bot.py").write_text("neu"); (o/"update.json").write_text('{"starts":3,"dateien":["bot.py"]}')
    a=subprocess.run([sys.executable,"-c","import ruecknahme; print(ruecknahme.update_zuruecknehmen())"],cwd=o,capture_output=True,text=True)
    assert a.stdout.strip().endswith("True") and (o/"bot.py").read_text()=="alt",a.stderr[-300:]

async def sicherung_jede_nacht():
    "7  Die Sicherung läuft einmal pro Nacht ab 3 Uhr und wandert nicht durch den Tag"
    ordner("nacht"); letzte=[0.0]; zeiten=[]; jetzt=datetime(2027,1,2,0,0)
    la,au,dt=si.letzte_automatische,si.automatisch,kern.datetime
    class Uhr(datetime):
        @classmethod
        def now(c,tz=None): return jetzt
    def lauf(): zeiten.append(jetzt); letzte[0]=jetzt.timestamp()
    si.letzte_automatische=lambda:letzte[0]; si.automatisch=lauf; kern.datetime=Uhr; zeit=kern.time; kern.time=NS(time=lambda:jetzt.timestamp(),monotonic=zeit.monotonic)
    try:
        for _ in range(3*24*5): await kern.StatusBot.nachts_sichern.coro(B); jetzt+=timedelta(minutes=20)
    finally: si.letzte_automatische,si.automatisch,kern.datetime,kern.time=la,au,dt,zeit
    assert [z.strftime("%d %H:%M") for z in zeiten]==[f"0{t} 03:00" for t in range(2,7)],zeiten

async def sichern_trotz_kaputter_db():
    "8  Auch mit kaputter Datenbank werden Einstellungen und Sounds gesichert, und der Bot warnt"
    o=ordner("kaputt8"); (o/"server.json").write_text('{"1":{}}'); (o/"verlauf.db").write_bytes(b"Muell"*2000); ih=B.ist_daheim; B.ist_daheim=lambda k:True; B.warn.kanal=5; B.warn.offen=[]; B.warn.aktiv=set()
    la=si.letzte_automatische; dt=kern.datetime
    class Uhr(datetime):
        @classmethod
        def now(c,tz=None): return datetime(2027,1,2,12)
    kern.datetime=Uhr
    try: await kern.StatusBot.nachts_sichern.coro(B); offen=list(B.warn.offen)
    finally: kern.datetime=dt; B.ist_daheim=ih; B.warn.kanal=None; B.warn.offen=[]; B.warn.aktiv=set()
    f=list((o/"sicherungen").glob("overwatch-auto-*.zip")); assert len(f)==1,"keine Sicherung"; d=si.lesen(f[0].read_bytes()); assert "server.json" in d and "verlauf.db" not in d; assert any("Verlauf" in t for t in offen),offen

async def apostroph():
    "9  Ein Apostroph im Servernamen verhindert nicht das Wiederherstellen"
    o=ordner("apo",'SERVER_NAME="Tom\'s Server"\nWARN_RAM=77\n'); z=si.lesen(si.erstellen()); assert "Tom's" in z["einstellungen.json"].decode()
    w.env_aendern(o/".env",{"WARN_RAM":"90"}); weg=si.einspielen(z,w.env_aendern,w.sauber)
    assert si.env_lesen()["WARN_RAM"]=="77" and weg==["SERVER_NAME"],weg

async def kaputte_datei_gemeldet():
    "10 Eine beschädigte warnungen.json steht in der Fehlerliste"
    ordner("melden"); konfig.WARNDATEI.write_text("{kaputt"); ueberwachung.Warnungen().laden(); konfig.WARNDATEI.unlink(); assert "warnungen.json" in fehlertexte()
async def bremse_gemeldet():
    "10b Bremst Discord beim Start, steht das in der Fehlerliste"
    import bot
    ordner("bremse"); r,t,tk=B.run,bot.time,konfig.TOKEN; B.run=MagicMock(side_effect=discord.HTTPException(NS(status=429,reason="x"),"x")); bot.time=NS(sleep=lambda s:None); konfig.TOKEN="x"
    try: bot.main()
    except SystemExit: pass
    finally: B.run,bot.time,konfig.TOKEN=r,t,tk
    assert "bremst" in fehlertexte()

async def nichts_ueberschreibt():
    "11 Nach dem Wiederherstellen überschreibt der alte Stand im Speicher nichts mehr"
    o=ordner("wieder"); (o/"warnungen.json").write_text('{"kanal":42}'); z=si.erstellen(); alt=konfig.WARNDATEI; konfig.WARNDATEI=o/"warnungen.json"
    W_=w.Web.__new__(w.Web); W_.update_sperre=asyncio.Lock(); W_.update_problem=lambda r:None; W_.spaeter_beenden=lambda:None
    async def stuecke(n): yield z
    r=NS(content=NS(iter_chunked=stuecke),remote="127.0.0.1")
    try: a=await W_.sicherung_zurueck(r); assert a.status==200,a.text; B.warn.kanal=7; B.warn.speichern(); assert json.loads(konfig.WARNDATEI.read_text())["kanal"]==42
    finally: konfig.WARNDATEI=alt; B.warn.kanal=None; konfig.gesperrt=False
async def sperre_loest_sich():
    "11b Wird eine Sicherung abgelehnt, speichert der Bot danach weiter"
    W_=w.Web.__new__(w.Web); W_.update_sperre=asyncio.Lock(); W_.update_problem=lambda r:None; W_.spaeter_beenden=lambda:None
    async def stuecke(n): yield b"Quatsch"
    a=await W_.sicherung_zurueck(NS(content=NS(iter_chunked=stuecke),remote="x")); assert a.status==400; konfig.schreiben(D/"t.json",{"a":1}); assert (D/"t.json").exists()

async def rollen_serverweit():
    "12 Rechte nur in einem Kanal reichen nicht für Auto-Rolle und Rollenauswahl"
    for ruf in (lambda i:b.autorolle.callback(i,None),lambda i:b.rollenauswahl.callback(i,"x",MagicMock())):
        i=MagicMock(); i.guild_id=77; i.permissions=P(manage_roles=True); i.user.guild_permissions=P(); i.response.send_message=AsyncMock(); i.channel.send=AsyncMock(); await ruf(i); assert "brauchst du das Recht" in i.response.send_message.call_args.args[0]

async def ordner_zurueck():
    "13 Klappt die erste Sicherung in einen neuen Ordner nicht, bleibt der alte eingestellt"
    o=ordner("dreizehn","SICHERUNG_ORDNER='/alt'\n"); neu=o/"neu"; neu.mkdir(); alt=konfig.ORDNER; konfig.ORDNER=o; W_=w.Web.__new__(w.Web); W_.env_sperre=asyncio.Lock(); au=si.automatisch; si.automatisch=MagicMock(side_effect=OSError("voll"))
    try: a=await W_.sicherung_ordner(anfrage({"ordner":str(neu)}))
    finally: konfig.ORDNER=alt; si.automatisch=au
    assert a.status==400 and si.env_lesen()["SICHERUNG_ORDNER"]=="/alt",si.env_lesen()

ALLE=(proxmox_kein_falsches_gruen,proxmox_keine_entwarnung,bericht_blockiert_nicht,einbetten_hinweis,stick_fehlt_trotz_ordner,heile_datenbank_bleibt,erst_datenbank,umfrage_ohne_schreibrecht,ruecknahme_unabhaengig,sicherung_jede_nacht,sichern_trotz_kaputter_db,apostroph,kaputte_datei_gemeldet,bremse_gemeldet,nichts_ueberschreibt,sperre_loest_sich,rollen_serverweit,ordner_zurueck)
async def main():
    schlecht=0
    for f in ALLE:
        try: await f(); print("ok     ",f.__doc__)
        except Exception as x: schlecht+=1; print("FEHLER ",f.__doc__,"|",type(x).__name__,str(x)[:160])
    if schlecht: sys.exit(f"{schlecht} Fehler")
    print("DURCHSICHT OK")
asyncio.run(main())
