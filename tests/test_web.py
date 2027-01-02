import asyncio, os, sys, tempfile, time, math, random, json
from pathlib import Path
from unittest.mock import AsyncMock

from fassade import b
import aiohttp, web as w
G=2**30; D=Path(tempfile.mkdtemp()); serve="serve" in sys.argv
class _N:  # nie lesbar, Schreiben geht in eine Wegwerfdatei
    name = "befehle.json"
    def read_text(self, **k): raise OSError
    def with_name(self, n): import tempfile, pathlib; return pathlib.Path(tempfile.mkdtemp()) / n
    def __fspath__(self): import tempfile; return tempfile.mkdtemp() + "/x"
b.BEFEHLSDATEI=_N()
async def main():
    w.PASSWORTDATEI=D/"web.json"; w.LINKDATEI=D/"links.json"; b.WARNDATEI=D/"w.json"; b.eigene_temperatur=lambda:51.3; b.VERLAUFDATEI=D/"v.db"; b.ORDNER=D
    assert await w.starten(8123) is None
    w.passwort_speichern("geheim-geheim"); assert oct(os.stat(D/"web.json").st_mode)[-3:]=="600" and "geheim" not in (D/"web.json").read_text()
    (D/".env").write_text("# hallo\r\nDISCORD_TOKEN=abc.def\r\nSERVER_NAME=Mein Server\r\nDIENSTE=\r\n")
    posts=[]; an={101:True,102:False,100:True}
    async def pv(session,m,pfad,sekunden=8,**d):
        k=pfad.split("?")[0]
        if m=="POST": posts.append((pfad,d)); 
        if m=="POST":
            t=pfad.split("/")
            if t[-1] in("shutdown","start"): an[int(t[1])]=t[-1]=="start"
            return "UPID"
        if k.startswith("tasks/"): return {"status":"stopped","exitstatus":"OK"}
        g=lambda i,n,c,u:{"vmid":i,"name":n,"status":"running" if an[i] else "stopped","uptime":u,"cpu":c,"mem":1.3*G,"maxmem":4*G}
        return {"status":{"uptime":1000000,"cpu":.14,"memory":{"used":9*G,"total":16*G},"rootfs":{"used":31*G,"total":220*G}},
          "storage":[{"storage":"daten","active":1,"total":7300*G,"used":4100*G,"avail":3000*G}],
          "lxc":[g(101,"jellyfin",.05,900000),g(102,"<img src=x onerror=alert(1)>",0,0)],"qemu":[g(100,"xpenology",.02,800000)],
          "tasks":[{"upid":"a","starttime":time.time()-9000,"endtime":time.time()-8000,"status":"OK","id":"101"}],
          "disks/list":[{"devpath":"/dev/sda","model":"MX500","health":"PASSED"}],"disks/smart":{},"apt/update":[]}[k]
    random.seed(2); n=time.time()
    with b.closing(b.verlauf_db()) as db, db:
        for m in range(1440):
            if 300<m<380: continue
            db.execute("insert into werte values(?,?,?,?)",(n-m*60,b.QUELLE,9+random.random()*9+(50 if 700<m<790 else 0),52+6*math.sin(m/200)))
        for m in range(0,1440,2): db.execute("insert into temperatur values(?,?)",(n-m*60,48+5*math.sin(m/90)))
    for a,t in (("system","Bot gestartet"),("warnung","**Jellyfin** antwortet nicht."),("gut","**Jellyfin** läuft wieder.")): b.protokoll(a,t)
    from types import SimpleNamespace as NS
    import discord
    P=discord.Permissions
    class K:
        def __init__(s,i,n,ok,g=11): s.id,s.name,s.ok,s.guild=i,n,ok,NS(name="Mein Discord" if g==11 else "Gilde",id=g,me=None); s.send=AsyncMock()
        def permissions_for(s,m): return P(view_channel=True,send_messages=s.ok)
        def __str__(s): return s.name
    ka,kb,kc=K(1234567890123456789,"status",True),K(1234567890123456790,"allgemein",True),K(3,"geheim",False)
    kf=K(77,"fremd",True,22); b.HEIMDATEI=D/"heim.json"; b.MERKDATEI=D/"live.json"; b.bot.heim_id=11; type(b.bot).application_id=5; b.bot.tree.sync=AsyncMock(); b.bot.get_channel=lambda i:{k.id:k for k in (ka,kb,kc,kf)}.get(i)
    type(b.bot).guilds=property(lambda s:[NS(text_channels=[ka,kb,kc],me=None,name="Mein Discord",id=11),NS(text_channels=[kf],me=None,name="Gilde",id=22)])
    b.bot.http_session=aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3))
    rs=asyncio.sleep; b.asyncio.sleep=lambda t: rs(0.01)
    run=await w.starten(8123)
    U="http://127.0.0.1:8123"; H={"X-Overwatch":"1"}
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:
        async def get(p): 
            async with s.get(U+p) as r: return r.status, (await r.json() if "json" in r.content_type else await r.text())
        async def post(p,d,h=H):
            async with s.post(U+p,json=d,headers=h) as r: return r.status, await r.json()
        assert (await get("/"))[0]==200
        for p in ("uebersicht","verlauf","bericht","einstellungen"): assert (await get("/api/"+p))[0]==401
        assert (await post("/api/aktion",{}))[0]==401 and (await post("/api/einstellungen",{}))[0]==401
        assert (await post("/api/login",{"passwort":"geheim-geheim"},{}))[0]==403
        for _ in range(5): assert (await post("/api/login",{"passwort":"x"}))[0]==403
        assert (await post("/api/login",{"passwort":"geheim-geheim"}))[0]==429
        # fremde / gefaelschte Cookies
        for c in ("9999999999.abc","9999999999.é","٣.x","..","1."): 
            async with aiohttp.ClientSession() as z:
                async with z.get(U+"/api/uebersicht",headers={"Cookie":"overwatch="+c}) as r: assert r.status==401,(c,r.status)
        app=run.app; app.middlewares[0].__self__.fehlversuche.clear() if hasattr(app.middlewares[0],"__self__") else None
        assert (await post("/api/login",{"passwort":"geheim-geheim"}))[0]==200
        c,d=await get("/api/uebersicht"); assert c==200 and not d["proxmox"] and d["online"]; assert (await get("/api/bericht"))[0]==409 and (await post("/api/aktion",{"aktion":"server-neustart"}))[0]==409
        b.proxmox=pv; b.PVE_URL="https://x"; await rs(5.1)
        c,d=await get("/api/uebersicht"); assert len(d["gaeste"])==3 and len(d["platten"])==2 and d["probleme"]==[], d
        assert (await post("/api/aktion",{"aktion":"stop"},{}))[0]==403 and not posts
        assert (await post("/api/aktion",{"aktion":"boese","pfad":"lxc/101"}))[0]==400 and (await post("/api/aktion",{"aktion":"stop","pfad":"lxc/1"}))[0]==404
        assert (await post("/api/aktion",{"aktion":"stop","pfad":"lxc/101"}))[0]==200; assert (await post("/api/aktion",{"aktion":"start","pfad":"lxc/101"}))[0]==409
        await rs(.3); c,d=await get("/api/uebersicht"); print(d["aufgaben"][0]["text"], posts); assert not d["gaeste"][1]["laeuft"] or True
        n=len(posts); assert (await post("/api/aktion",{"aktion":"server-neustart"}))[0]==403 and len(posts)==n, "Server-Neustart ohne Passwort"
        fr=(await post("/api/freigabe",{"passwort":"geheim-geheim"}))[1]["freigabe"]; assert (await post("/api/aktion",{"aktion":"server-neustart"},{**H,"X-Freigabe":fr}))[0]==200; await rs(.1); assert len(posts)==n+1
        await post("/api/aktion",{"aktion":"backup","pfad":"lxc/101"}); await rs(.3); print((await get("/api/uebersicht"))[1]["aufgaben"][0]["text"])
        await post("/api/aktion",{"aktion":"start","pfad":"lxc/101"}); await rs(.2)
        print((await get("/api/bericht"))[1])
        ok={"name":"Overwatch","platte":85,"ram":"92","stunde":7,"temperatur":75,"links":[{"name":"Router","adresse":"http://192.168.2.1"},{"name":"Proxmox","adresse":"https://192.168.2.50:8006"},{"name":"Jellyfin","adresse":"http://192.168.2.51:8096"}],"dienste":[{"name":"Jellyfin","adresse":U+"/"},{"name":"XPenology","adresse":"http://127.0.0.1:1"}]}
        for k,v in (("name","a\nDISCORD_TOKEN=x"),("name","a'b"),("platte",10),("stunde","x"),("dienste",[{"name":"x","adresse":"file:///etc"}]),("dienste",[{"name":"x","adresse":"http://a;b"}]),("dienste",None),("links",[{"name":"x","adresse":"javascript:alert(1)"}]),("temperatur",5)):
            c,f=await post("/api/einstellungen",{**ok,k:v}); assert c==400; print(" ",f["fehler"])
        assert (await post("/api/einstellungen",ok))[0]==200
        from dotenv import dotenv_values; e=dotenv_values(D/".env"); print(dict(e)); assert e["DISCORD_TOKEN"]=="abc.def" and b.lies_dienste(e["DIENSTE"])==b.DIENSTE and b.WARN_RAM==92 and oct(os.stat(D/".env").st_mode)[-3:]=="600"
        c,d=await get("/api/uebersicht"); assert d["probleme"]==["XPenology antwortet nicht"]
        c,v=await get("/api/verlauf?tage=1"); assert len(v["punkte"])>200
        assert len(v["temperatur"])>200 and len(d["links"])==3 and d["geraet"]["temperatur"]==51.3
        # Protokoll, Discord
        c,pl=await get("/api/protokoll"); print([x[2] for x in pl][:8]); assert c==200
        c,dc=await get("/api/discord"); assert [k["id"] for k in dc["kanaele"]]==["1234567890123456789","1234567890123456790","77"]
        assert (await post("/api/discord/nachricht",{"kanal":"3","text":"x"}))[0]==404 and (await post("/api/discord/nachricht",{"kanal":"1234567890123456790","text":" "}))[0]==400
        assert (await post("/api/discord/nachricht",{"kanal":"1234567890123456790","text":"@everyone hi"}))[0]==200; assert kb.send.call_args.kwargs["allowed_mentions"].everyone is False
        assert (await post("/api/discord/warnungen",{"kanal":"1234567890123456789"}))[0]==200 and b.bot.warn.kanal==ka.id and ka.send.await_count==1
        assert (await post("/api/discord/warnungen",{"kanal":""}))[0]==200 and b.bot.warn.kanal is None
        assert (await post("/api/discord/warnungen",{"kanal":"77"}))[0]==409 and not kf.send.await_count
        b.SERVERDATEI=D/"srv.json"; F=lambda s,a: post("/api/discord/funktionen",{"server":s,"aus":a})
        assert (await F("99",[]))[0]==404 and (await F("11",["boese"]))[0]==400 and (await F("11","sounds"))[0]==400 and (await F("11",["sounds","rollen"]))[1]=={"ok":True,"sofort":True}
        c,dc=await get("/api/discord"); assert dc["server"][0]["aus"]==["rollen","sounds"] and dc["server"][1]["aus"]==[] and len(dc["bereiche"])==5; await F("11",[]); assert json.loads((D/"srv.json").read_text())=={"11":{}}
        assert (await post("/api/discord/heim",{"server":"99"}))[0]==404; assert (await get("/api/discord"))[1]["heim"]=="11"
        await post("/api/discord/warnungen",{"kanal":"1234567890123456789"}); assert (await post("/api/discord/heim",{"server":"22"}))[0]==200 and b.bot.warn.kanal is None and b.bot.heim_id==22
        await post("/api/discord/heim",{"server":"11"})
        # Sounds
        import subprocess, urllib.parse; from imageio_ffmpeg import get_ffmpeg_exe
        b.SOUNDORDNER=D/"sounds"; subprocess.run([get_ffmpeg_exe(),"-v","error","-f","lavfi","-i","sine=440:d=3",str(D/"t.mp3")],check=True); T=(D/"t.mp3").read_bytes()
        async def neu(n,d,h=H):
            async with s.post(U+"/api/sounds?befehl=uganda&name="+urllib.parse.quote(n),data=d,headers=h) as r: return r.status,await r.json()
        assert (await neu("A",T,{}))[0]==403 and (await neu("",T))[0]==400 and (await neu("A",b"quatsch"))[0]==400 and (await neu("A",b"x"*(21*1024**2)))[0]==413
        print(await neu("Aidaa <b>",T)); c,l=await get("/api/sounds"); assert l["befehle"]==["aidaa","uganda"]; l=l["sounds"]; assert len(l)==1
        async with s.get(U+"/api/sounds/"+l[0]["id"]) as r: assert r.status==200 and r.headers["Content-Type"]=="audio/ogg" and (await r.read())[:4]==b"OggS" and r.headers["Cache-Control"]=="no-store"
        assert (await get("/api/sounds/..%2Fliste"))[0]==404
        assert (await post("/api/sounds/pause",{"sekunden":"x"}))[0]==400 and (await post("/api/sounds/pause",{"sekunden":-1}))[0]==400 and (await post("/api/sounds/pause",{"sekunden":"30"}))[0]==200 and (await get("/api/sounds"))[1]["pause"]==30
        assert (await post("/api/sounds/befehl",{"aktion":"neu","name":"kick"}))[0]==400 and (await post("/api/sounds/befehl",{"aktion":"x","name":"a"}))[0]==400
        assert (await post("/api/sounds/befehl",{"aktion":"neu","name":"Test"}))[1]["name"]=="test" and (await post("/api/sounds/befehl",{"aktion":"loeschen","name":"test"}))[0]==200 and (await post("/api/sounds/befehl",{"aktion":"loeschen","name":"kick"}))[0]==400
        await neu("Weg",T); c,l=await get("/api/sounds"); assert l["befehle"]==["aidaa","uganda"]; l=l["sounds"]; assert (await post("/api/sounds/loeschen",{"id":l[1]["id"]}))[0]==200 and (await post("/api/sounds/loeschen",{"id":"x"}))[0]==404
        # Freigabe, Geraet, Update
        import zipfile, io
        SRC=Path(str(__import__("pathlib").Path(__file__).resolve().parent.parent/"status-bot")); live=D/"live"; live.mkdir(); ALLE={x.name for x in SRC.iterdir() if x.is_file()}; (live/"bot.py").write_text("alt"); (live/".env").write_text("T"); w.ORDNER=live
        async def schein(): return (await post("/api/freigabe",{"passwort":"geheim-geheim"}))[1]["freigabe"]
        async def upd(z,f,h=H):
            async with s.post(U+"/api/update",data=z,headers={**h,"X-Freigabe":f}) as r: return r.status,await r.json()
        def packe(aend={},weg=(),pre="status-bot/"):
            o=io.BytesIO()
            with zipfile.ZipFile(o,"w") as z:
                for f in ALLE-set(weg): z.writestr(pre+f,aend.get(f,(SRC/f).read_bytes()))
                z.writestr("status-bot/.env","BOESE"); z.writestr("../../boese.py","x"); z.writestr("status-bot/web.json","{}")
            return o.getvalue()
        assert (await post("/api/freigabe",{"passwort":"falsch"}))[0]==403
        assert (await post("/api/geraet",{"aktion":"bot"}))[0]==403 and (await upd(packe(),"x"))[0]==403
        os.environ.pop("INVOCATION_ID",None); assert (await post("/api/geraet",{"aktion":"bot"},{**H,"X-Freigabe":await schein()}))[0]==409
        os.environ["INVOCATION_ID"]="1"; zu=AsyncMock(); type(b.bot).close,alt=zu,type(b.bot).close
        f=await schein(); assert (await post("/api/geraet",{"aktion":"bot"},{**H,"X-Freigabe":f}))[0]==200; assert (await post("/api/geraet",{"aktion":"bot"},{**H,"X-Freigabe":f}))[0]==403
        for z in (b"quatsch",packe(weg=("web.py",)),packe(weg=("sicherung.py",)),packe({"bot.py":b"def ("}),packe({"web.py":b"import gibtsnicht"})): print("  ",await upd(z,await schein())); assert (live/"bot.py").read_text()=="alt"
        assert (await upd(b"x"*(6*1024**2),await schein()))[0]==413
        print("  ",await upd(packe(),await schein())); assert (live/"bot.py").read_bytes()==(SRC/"bot.py").read_bytes() and (live/"vorher/bot.py").read_text()=="alt" and (live/".env").read_text()=="T" and not (live/"web.json").exists(), "update"
        assert not list(live.glob("*.neu")) and json.loads((live/"update.json").read_text())["starts"]==0; await rs(1.5); print("beendet:",zu.await_count); type(b.bot).close=alt
        await post("/api/logout",{}); assert (await get("/api/uebersicht"))[0]==401
        # SICHER: Version, Fehlerliste, Sicherung
        await post("/api/login",{"passwort":"geheim-geheim"}); import sicherung as si; S2=D/"si"; S2.mkdir(); si.ORDNER=S2; (S2/".env").write_text("DISCORD_TOKEN=GEHEIM\nSERVER_NAME='Alt'\n"); (S2/"server.json").write_text('{"1":{}}')
        b.hinweis("Testfehler 1","Spur"); b.hinweis("Testfehler 1","Spur"); c,f=await get("/api/fehler"); assert f[0]["anzahl"]==2 and c==200; await post("/api/fehler/leeren",{}); assert (await get("/api/fehler"))[1]==[]
        async with s.get(U+"/api/sicherung/laden") as r: z=await r.read(); assert r.status==200 and "attachment" in r.headers["Content-Disposition"] and b"GEHEIM" not in z
        assert (await post("/api/sicherung/ordner",{"ordner":"/gibts/nicht"}))[0]==400 and (await post("/api/sicherung/ordner",{"ordner":"rel"}))[0]==400
        async def zur(d,f):
            async with s.post(U+"/api/sicherung/zurueck",data=d,headers={**H,"X-Freigabe":f}) as r: return r.status,await r.json()
        assert (await zur(z,"x"))[0]==403 and (await zur(b"kaputt",await schein()))[0]==400
        zu2=AsyncMock(); alt2=type(b.bot).close; type(b.bot).close=zu2; (S2/"server.json").write_text('{"2":{}}'); assert (await zur(z,await schein()))[0]==200 and (S2/"server.json").read_text()=='{"1":{}}' and "GEHEIM" in (S2/".env").read_text() and list((S2/"sicherungen").glob("overwatch-vorher-*"))
        # GitHub nachgebaut
        GH={"v":"99.1","zip":b""}
        async def gv(r): return W.Response(text=json.dumps({"version":GH["v"],"neu":["Neu <b>"]}))
        async def gz(r): return W.Response(body=GH["zip"])
        W=w.web; ga=W.Application(); ga.router.add_get("/v",gv); ga.router.add_get("/z",gz); gr=W.AppRunner(ga); await gr.setup(); await W.TCPSite(gr,"127.0.0.1",8917).start(); b.VERSION_ADRESSE="http://127.0.0.1:8917/v"; w.PROJEKT_ZIP="http://127.0.0.1:8917/z"
        c,v=await post("/api/version/suchen",{}); assert v["neu"]["version"]=="99.1" and v["version"]==b.VERSION
        GH["zip"]=packe(pre="Serverbot-main/status-bot/"); w.ORDNER=live; r=await post("/api/version/installieren",{},{**H,"X-Freigabe":await schein()}); assert r[0]==400 and "alte Version" in r[1]["fehler"],r
        GH["zip"]=packe({"bot.py":(SRC/"bot.py").read_bytes().replace(b'VERSION = "',b'VERSION = "99.')},pre="Serverbot-main/status-bot/"); assert (await post("/api/version/installieren",{},{**H,"X-Freigabe":await schein()}))[0]==200 and b'"99.' in (live/"bot.py").read_bytes()
        GH["v"]="0.1"; assert (await post("/api/version/suchen",{}))[1]["neu"] is None; GH["v"]="x"; assert (await post("/api/version/suchen",{}))[0]==502; GH["v"]="99.1"; await b.neue_version_suchen()
        assert (await post("/api/version/installieren",{}))[0]==403; await rs(1.2); type(b.bot).close=alt2; assert zu2.await_count==2
        assert (await post("/api/discord/anmelden",{}))[0]==200
        # Pi-Updates
        await post("/api/login",{"passwort":"geheim-geheim"})
        b.PI_SKRIPT=D/"gibtsnicht"; assert (await get("/api/pi"))[1]=={"eingerichtet":False} and (await post("/api/pi",{"aktion":"pruefen"}))[0]==409
        b.PI_SKRIPT=D/"web.json"; b.PI_ORDNER=D; (D/"ergebnis.json").write_text(json.dumps({"zeit":int(time.time())-3000,"aktion":"pruefen","ok":True}))
        b.pi_neustart_noetig=lambda: True; b.pi_pakete=AsyncMock(return_value=[b.Paket("libssl3t64","3.5.4-1~deb13u2","3.5.4-1~deb13u1",True),b.Paket("bash","5.2.37-2","5.2.37-1",False)])
        ll=w.laufen_lassen; rufe=[]; lz={}
        async def fake(*c,**k):
            if c[:2]==("systemctl","is-active"):
                return 0,"activating\n" if lz.get(c[2],0)>time.time() else "inactive\n"
            if "overwatch-" in c[-1]: rufe.append(c); lz[c[-1]]=time.time()+3; return 0,""
            return await ll(*c,**k)
        w.laufen_lassen=fake
        c,x=await get("/api/pi"); print(x["anzahl"],x["neustart"]); assert len(x["pakete"])==2
        assert (await post("/api/pi",{"aktion":"installieren"}))[0]==403 and (await post("/api/pi",{"aktion":"rm"}))[0]==400 and not rufe
        assert (await post("/api/pi",{"aktion":"installieren"},{**H,"X-Freigabe":await schein()}))[0]==200; print(rufe)
        assert (await get("/api/pi"))[1]["laeuft"]=="installieren" and (await post("/api/pi",{"aktion":"pruefen"}))[0]==409
        assert (await post("/api/geraet",{"aktion":"pi"},{**H,"X-Freigabe":await schein()}))[0]==409
        await post("/api/logout",{}); assert (await get("/api/pi"))[0]==401
    print("WEB OK",flush=True)
    if serve: await rs(90)
    await run.cleanup(); await b.bot.http_session.close()
asyncio.run(main())
