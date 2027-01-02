import asyncio, ssl, subprocess, sys, tempfile
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

from fassade import b
import aiohttp, discord
from aiohttp import web
UP="UPID:pve:0001:02:AB:vzreboot:101:statusbot@pve!bot:"
def mk(uid=1):
    i=MagicMock(); i.user.id=uid
    for o,n in((i.response,"send_message"),(i.response,"edit_message"),(i.response,"defer"),(i.followup,"send"),(i,"edit_original_response")): setattr(o,n,AsyncMock())
    return i
class _N:  # nie lesbar, Schreiben geht in eine Wegwerfdatei
    name = "befehle.json"
    def read_text(self, **k): raise OSError
    def with_name(self, n): import tempfile, pathlib; return pathlib.Path(tempfile.mkdtemp()) / n
    def __fspath__(self): import tempfile; return tempfile.mkdtemp() + "/x"
b.BEFEHLSDATEI=_N()
async def main():
    b.VERLAUFDATEI=__import__("pathlib").Path(tempfile.mkdtemp())/"v.db"
    d=tempfile.mkdtemp()
    subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-keyout",d+"/k","-out",d+"/c","-days","1","-subj","/CN=pve"],check=True,capture_output=True)
    fp=subprocess.run(["openssl","x509","-in",d+"/c","-noout","-fingerprint","-sha256"],capture_output=True,text=True).stdout.strip().split("=")[1]
    posts=[]; st={"exit":"OK","code":200,"n":0}
    J=lambda x: web.json_response({"data":x})
    async def lxc(r): return J([{"vmid":"101","name":"bots","status":"running"},{"vmid":102,"name":"jellyfin","status":"stopped"},{"vmid":900,"name":"tpl","status":"stopped","template":1}])
    async def qemu(r): return J([{"vmid":100,"name":"xpenology","status":"running"}])
    async def post(r):
        posts.append((r.path,dict(await r.post())))
        return web.Response(status=st["code"]) if st["code"]!=200 else J(UP)
    async def task(r):
        assert r.match_info["u"]==UP; st["n"]+=1
        return J({"status":"running"} if st["n"]%2 else {"status":"stopped","exitstatus":st["exit"]})
    app=web.Application(); P="/api2/json/nodes/pve/"
    app.router.add_get(P+"lxc",lxc);app.router.add_get(P+"qemu",qemu);app.router.add_get(P+"tasks/{u}/status",task)
    app.router.add_post(P+"status",post);app.router.add_post(P+"{a}/{i}/status/{c}",post)
    async def sto(r):
        assert r.query["content"]=="backup"; return J([{"storage":"local","active":1,"avail":5*2**30},{"storage":"hdd","active":1,"avail":900*2**30},{"storage":"weg","active":0,"avail":9**20}])
    async def apt(r): return web.Response(status=403) if st.get("apt") else J([{"Package":"bash","OldVersion":"5.1","Version":"5.2","Origin":"Debian"},{"Package":"pve-manager","OldVersion":"9.1.1","Version":"9.1.2","Origin":"Proxmox"}])
    async def ping(r): st["ping"]=st.get("ping",0)+1; return web.Response(text="OK")
    app.router.add_get(P+"storage",sto);app.router.add_get(P+"apt/update",apt);app.router.add_post(P+"vzdump",post);app.router.add_get("/ping",ping)
    run=web.AppRunner(app);await run.setup();ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(d+"/c",d+"/k")
    await web.TCPSite(run,"127.0.0.1",8908,ssl_context=ctx).start(); await web.TCPSite(run,"127.0.0.1",8909).start()
    b.PVE_URL,b.PVE_NODE,b.PVE_TOKEN,b.PVE_FINGERPRINT="https://127.0.0.1:8908","pve","t",fp
    rs=asyncio.sleep; b.asyncio.sleep=lambda t: rs(0)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as s:
        b.bot.http_session=s; b.bot.besitzer_id=1
        C=b.container_neustart.callback; S=b.server_neustart.callback
        # Fremde
        for f in (lambda i:C(i,"lxc/101"),S):
            i=mk(2); await f(i); assert "nur der Besitzer" in i.response.send_message.call_args.args[0]; i.followup.send.assert_not_awaited()
        assert not await b.Bestaetigen(None,"neustart").interaction_check(mk(2)) and await b.Bestaetigen(None,"neustart").interaction_check(mk(1))
        assert await b.container_vorschlaege(mk(2),"")==[]
        print([c.name for c in await b.container_vorschlaege(mk(),"")],[c.value for c in await b.container_vorschlaege(mk(),"jel")])
        async def lauf(ziel):
            i=mk(); await C(i,ziel); v=i.followup.send.call_args.kwargs["view"]; assert v
            j=mk(); await v.ja.callback(j); return i.followup.send.call_args.args[0], j.edit_original_response.call_args.kwargs["content"]
        print(await lauf("lxc/101")); assert posts[-1]==(P+"lxc/101/status/reboot",{"timeout":"180"})
        print(await lauf("jellyfin")); assert posts[-1]==(P+"lxc/102/status/start",{})
        print(await lauf("100")); assert posts[-1][0]==P+"qemu/100/status/reboot"
        st["exit"]="VM 100 shutdown failed"; print(await lauf("100"))
        st["code"]=403; print(await lauf("100")); st["code"]=200
        n=len(posts); i=mk(); await C(i,"tpl"); assert "nicht eindeutig" in i.followup.send.call_args.args[0]
        i=mk(); await S(i); assert len(posts)==n
        j=mk(); await i.response.send_message.call_args.kwargs["view"].ja.callback(j); assert posts[-1]==(P+"status",{"command":"reboot"}); print(j.edit_original_response.call_args.kwargs["content"])
        # Stop / Start
        async def cmd(f,ziel):
            i=mk(); await f.callback(i,ziel); c=i.followup.send.call_args; v=c.kwargs.get("view")
            if not v: return c.args[0]
            j=mk(); await v.ja.callback(j); return c.args[0], j.edit_original_response.call_args.kwargs["content"]
        st["exit"]="OK"
        print(await cmd(b.container_stop,"101")); assert posts[-1]==(P+"lxc/101/status/shutdown",{"timeout":"180"})
        print(await cmd(b.container_stop,"102"), await cmd(b.container_start,"101")); print(await cmd(b.container_start,"102")); assert posts[-1][0].endswith("102/status/start")
        b.socket.gethostname=lambda:"bots"; n=len(posts); assert "eigener" in await cmd(b.container_stop,"101") and len(posts)==n
        i=mk(2); await b.container_stop.callback(i,"100"); await b.backup.callback(i,"100"); assert len(posts)==n and i.followup.send.await_count==0
        # Backup
        i=mk(); await b.backup.callback(i,"101"); c=i.followup.send.call_args; print(c.args[0]); j=mk(); j.channel.send=AsyncMock(); await c.kwargs["view"].ja.callback(j)
        print(posts[-1], j.channel.send.call_args.args[0]); assert posts[-1][1]["storage"]=="hdd" and posts[-1][1]["remove"]=="0"
        st["exit"]="job errors"; j=mk(); j.channel.send=AsyncMock(); await b.BackupBestaetigen(b.Gast("lxc",101,"bots",True),"hdd").ja.callback(j); assert "fehlgeschlagen" in j.channel.send.call_args.args[0]
        st["code"]=403; j=mk(); await b.BackupBestaetigen(b.Gast("lxc",101,"bots",True),"hdd").ja.callback(j); assert "lehnt das ab" in j.edit_original_response.call_args.kwargs["content"]
        # Updates
        i=mk(); await b.updates.callback(i); print(i.followup.send.call_args.kwargs["embed"].description)
        st["apt"]=403; print(await b.pruefe_updates(s))
        # Waechter
        b.WAECHTER_URL="http://127.0.0.1:8909/ping"; await b.StatusBot.lebenszeichen.coro(b.bot); assert st["ping"]==1
        b.WAECHTER_URL="http://127.0.0.1:1/x"; await b.StatusBot.lebenszeichen.coro(b.bot)
    # setup_hook: Registrierung mit/ohne Proxmox
    for url,soll in(("",20),("https://x",28)):
        b.PVE_URL=url; b.bot.tree.sync=AsyncMock(); b.bot.application_info=AsyncMock(return_value=NS(team=None,owner=NS(id=42),flags=NS(gateway_guild_members=False,gateway_guild_members_limited=False)))
        async def hook():
            b.bot.aktualisieren=MagicMock(); b.bot.ueberwachen=MagicMock(); b.bot.aufzeichnen=MagicMock(); b.bot.lebenszeichen=MagicMock(); b.bot.pi_updates_melden=MagicMock(); b.bot.version_melden=MagicMock(); b.bot.nachts_sichern=MagicMock(); await b.bot.setup_hook(); await b.bot.http_session.close(); return
        b.SOUNDORDNER=b.Path("/tmp/keine-sounds"); [b.bot.tree.add_command(c) for c in b.bot.allgemeine_befehle+b.bot.heim_befehle]; b.bot.allgemeine_befehle=[]; b.bot.heim_befehle=[]
        await hook(); assert b.bot.besitzer_id==42 and len(b.bot.tree.get_commands())==0 and len(b.bot.allgemeine_befehle)==16 and len(b.bot.heim_befehle)==soll-16
    b.HEIMDATEI=b.Path("/tmp/heim-x.json")
    [c.to_dict(b.bot.tree) for c in b.bot.allgemeine_befehle+b.bot.heim_befehle]
    await run.cleanup(); print("NEUSTART OK")
asyncio.run(main())
