import asyncio, sys, tempfile, json, base64, subprocess
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

from fassade import b
import discord, aiohttp
from aiohttp import web as W
from imageio_ffmpeg import get_ffmpeg_exe
D=Path(tempfile.mkdtemp()); b.SOUNDORDNER=D/"sounds"; b.VERLAUFDATEI=D/"v"
def ton(f,*a): subprocess.run([get_ffmpeg_exe(),"-v","error","-f","lavfi","-i",*a,str(D/f)],check=True); return D/f
def I(perm=discord.Permissions.all(),u=1):
    i=MagicMock(); i.permissions=perm; i.user.id=u; i.channel_id=77
    i.response.send_message=AsyncMock(); i.response.defer=AsyncMock(); i.followup.send=AsyncMock(); i.delete_original_response=AsyncMock(); return i
class _N:  # nie lesbar, Schreiben geht in eine Wegwerfdatei
    name = "befehle.json"
    def read_text(self, **k): raise OSError
    def with_name(self, n): import tempfile, pathlib; return pathlib.Path(tempfile.mkdtemp()) / n
    def __fspath__(self): import tempfile; return tempfile.mkdtemp() + "/x"
b.BEFEHLSDATEI=_N()
async def main():
    C={n:b.sound_befehl(n) for n in ("aidaa","uganda")}; b.aidaa=C["aidaa"]; ug=C["uganda"]
    h0=b.sound_hinzufuegen; b.sound_hinzufuegen=lambda n,q,x="aidaa": h0(n,q,x)
    i=I(); await b.aidaa.callback(i); assert "noch keine" in i.response.send_message.call_args.args[0]
    e=await b.sound_hinzufuegen("Aidaa",ton("a.mp3","sine=440:d=2.5")); w=base64.b64decode(e["wellen"]); print(e["dauer"],len(w),max(w)); assert abs(e["dauer"]-2.5)<.1 and len(w)<=256 and max(w)==255
    e2=await b.sound_hinzufuegen("Lang",ton("l.wav","sine=300:d=75")); assert 59<e2["dauer"]<61 and len(base64.b64decode(e2["wellen"]))==256
    (D/"x.mp3").write_text("quatsch"); (D/"p.m3u8").write_text("#EXTM3U\n#EXTINF:1,\nhttp://127.0.0.1/x\n")
    for n,f in (("aidaa","a.mp3"),("X","x.mp3"),("P","p.m3u8")):
        try: await b.sound_hinzufuegen(n,D/f); assert 0
        except ValueError as x: print(" ",x)
    assert len(list(b.SOUNDORDNER.glob("*.ogg")))==2
    # echte HTTP-Anfrage der Bibliothek gegen einen nachgebauten Discord-Server
    got={}
    async def msg(r):
        got["auth"]=r.headers["Authorization"]; m=await r.multipart()
        async for t in m: got[t.name]=(t.headers.get("Content-Type"),t.filename,await t.read())
        return W.json_response({"id":"1"})
    app=W.Application(); app.router.add_post("/channels/77/messages",msg); run=W.AppRunner(app); await run.setup(); await W.TCPSite(run,"127.0.0.1",8911).start()
    discord.http.Route.BASE="http://127.0.0.1:8911"; h=b.bot.http; h.token="T"; h._HTTPClient__session=aiohttp.ClientSession(); h._global_over=asyncio.Event(); h._global_over.set(); h.connector=None; h.loop=asyncio.get_running_loop()
    i=I(); await b.aidaa.callback(i,e["id"]); i.delete_original_response.assert_awaited()
    pj=json.loads(got["payload_json"][2]); print(got["payload_json"][0],{**pj,"attachments":[{**pj["attachments"][0],"waveform":"..."}]},got["files[0]"][:2]); assert got["files[0]"][2][:4]==b"OggS" and b"OpusHead" in got["files[0]"][2][:80]
    i=I(u=20); await ug.callback(i); assert "/uganda gibt es noch keine" in i.response.send_message.call_args.args[0]
    u=await b.sound_hinzufuegen("Aidaa",D/"a.mp3","uganda"); i=I(u=20); await ug.callback(i,"Lang"); assert "gibt es nicht" in i.response.send_message.call_args.args[0]; i=I(u=20); await ug.callback(i); i.delete_original_response.assert_awaited()
    b.sound_loeschen(u["id"]); L=json.loads((b.SOUNDORDNER/"liste.json").read_text()); [x.pop("befehl") for x in L]; (b.SOUNDORDNER/"liste.json").write_text(json.dumps(L)); assert len(b.sounds_lesen("aidaa"))==2 and not b.sounds_lesen("uganda")
    i=I(); await b.aidaa.callback(i,"Lang"); assert "Warte noch" in i.response.send_message.call_args.args[0]
    i=I(u=2); await b.aidaa.callback(i,"LANG"); i.delete_original_response.assert_awaited(); i=I(u=3); await b.aidaa.callback(i); i.delete_original_response.assert_awaited()
    i=I(discord.Permissions(send_messages=True),4); await b.aidaa.callback(i); i.response.defer.assert_not_awaited()
    i=I(u=5); await b.aidaa.callback(i,"gibtsnicht"); assert "gibt es nicht" in i.response.send_message.call_args.args[0]
    # Befehle anlegen, loeschen, Wartezeit
    B=b.bot; B.tree.sync=AsyncMock(); b.BEFEHLSDATEI=_N(); type(B).guilds=property(lambda s:[NS(id=22,name="G")]); B.http_session=None; [(B.allgemeine_befehle.append(c),B.tree.remove_command(c.name)) for c in B.tree.get_commands()]; cm=lambda: {c.name for c in B.tree.get_commands(guild=discord.Object(22))}; await B.befehle_anmelden(); vorher=cm(); B.tree.sync=AsyncMock()
    assert await b.soundbefehl_anlegen(" /Fanfäre ")==("fanfäre",True) and "fanfäre" in cm() and B.tree.sync.await_count==2
    for n in ("fanfäre","kick","backup","container-stop","a b","","x"*33,"<b>"):
        try: await b.soundbefehl_anlegen(n); assert 0,n
        except ValueError as x: pass
    chk=lambda n: B.tree.interaction_check(NS(data={"name":n},guild_id=22,type=discord.InteractionType.autocomplete)); B.heim_id=11
    assert await chk("fanfäre") and await chk("kick") and not await chk("status")
    await b.sound_hinzufuegen("F",D/"a.mp3","fanfäre"); z=len(b.sounds_lesen()); await b.soundbefehl_loeschen("fanfäre"); assert len(b.sounds_lesen())==z-1 and not await chk("fanfäre") and cm()==vorher
    B.tree.sync=AsyncMock(side_effect=discord.HTTPException(NS(status=500,reason="x"),"n"))
    for f,n in((b.soundbefehl_anlegen,"neu"),(b.soundbefehl_loeschen,"uganda")):
        try: await f(n); assert 0
        except ValueError as x: print(" ",x)
    assert b.sound_einstellungen()["befehle"]==["aidaa","uganda"] and not B.hat_befehl(22,"neu") or 1
    # FRIST: traege Anmeldung
    warte=asyncio.Event()
    async def lahm(**k): await warte.wait()
    B.tree.sync=lahm; echt=b.anmelden_mit_frist; b.anmelden_mit_frist=lambda: echt(0.1)
    assert await b.soundbefehl_anlegen("lahm")==("lahm",False) and "lahm" in b.sound_einstellungen()["befehle"] and len(B.hintergrund)==1
    warte.set(); await asyncio.sleep(.05); assert not B.hintergrund; await b.soundbefehl_loeschen("lahm"); b.anmelden_mit_frist=echt
    b.sound_einstellungen_schreiben(pause=0); 
    for _ in(1,2): i=I(u=30); await b.aidaa.callback(i); i.delete_original_response.assert_awaited()
    b.sound_einstellungen_schreiben(pause=60); i=I(u=30); await b.aidaa.callback(i); print(" ",i.response.send_message.call_args.args[0]); b.sound_einstellungen_schreiben(pause=0)
    b.bot.http.request=AsyncMock(side_effect=discord.Forbidden(NS(status=403,reason="x"),"n")); i=I(u=6); await b.aidaa.callback(i); assert "fehlt" in i.followup.send.call_args.args[0]
    assert [c.name for c in await b.aidaa._params["sound"].autocomplete(i,"ai")]==["Aidaa"]; b.sound_loeschen(e["id"]); assert len(list(b.SOUNDORDNER.glob("*.ogg")))==1
    await h._HTTPClient__session.close(); await run.cleanup(); print("SOUND OK")
asyncio.run(main())
