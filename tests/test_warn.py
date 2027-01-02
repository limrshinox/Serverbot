import asyncio, json, sys, tempfile, time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

from fassade import b
import discord
G=2**30; now=int(time.time())
class _N:  # nie lesbar, Schreiben geht in eine Wegwerfdatei
    name = "befehle.json"
    def read_text(self, **k): raise OSError
    def with_name(self, n): import tempfile, pathlib; return pathlib.Path(tempfile.mkdtemp()) / n
    def __fspath__(self): import tempfile; return tempfile.mkdtemp() + "/x"
b.BEFEHLSDATEI=_N()
async def main():
    b.bot.heim_id=1
    b.VERLAUFDATEI=Path(tempfile.mkdtemp())/"v.db"; b.eigene_temperatur=lambda: grad[0]; grad=[50]
    b.WARNDATEI=Path(tempfile.mkdtemp())/"w.json"
    w=b.Warnungen()
    # Prozent mit Verzoegerung und Hysterese
    for p in (91,91): w.melde_prozent("x","X",p,90)
    assert not w.offen; w.melde_prozent("x","X",92,90); assert len(w.offen)==1
    w.melde_prozent("x","X",88,90); assert len(w.offen)==1
    w.melde_prozent("x","X",80,90); assert len(w.offen)==2; print(w.offen)
    # Berichtszeit
    t=datetime(2026,12,30,7,59); w.letzter_bericht=datetime(2026,12,29,8,0,30).timestamp()
    assert not w.bericht_faellig(t) and w.bericht_faellig(t+timedelta(minutes=1)); w.letzter_bericht=t.timestamp()+90; assert not w.bericht_faellig(t+timedelta(hours=5))
    # nachgebaute Proxmox-Antworten
    down=[False]; full=[50]; pfade=[]
    async def pv(session,m,pfad,sekunden=8,**d):
        pfade.append(pfad)
        if down[0]: raise asyncio.TimeoutError
        k=pfad.split("?")[0]
        return {"status":{"uptime":100000,"cpu":.1,"memory":{"used":4*G,"total":16*G},"rootfs":{"used":10*G,"total":200*G}},
         "storage":[{"storage":"local","active":1,"total":100,"used":99},{"storage":"daten","active":1,"total":100,"used":full[0]},{"storage":"nas","active":0,"total":0,"used":0}],
         "lxc":[{"vmid":101,"name":"bots","status":"running","uptime":7200,"cpu":.05,"mem":G//2,"maxmem":G},{"vmid":102,"name":"jelly","status":"stopped","uptime":0}],"qemu":[],
         "tasks":[{"upid":"a","starttime":now-20000,"endtime":now-19000,"status":"OK","id":"101"},{"upid":"b","starttime":now-10000,"endtime":now-9000,"status":"job errors","id":""},{"upid":"c","starttime":now-100},{"upid":"alt","starttime":now-170000,"endtime":now-169000,"status":"OK"}],
         "disks/list":[{"devpath":"/dev/sda","model":"WDC WD30EZRZ","health":"PASSED","wearout":"N/A"},{"devpath":"/dev/sdb","model":"MX500","health":"PASSED","wearout":95},{"devpath":"/dev/sdc","health":"UNKNOWN"}],
         "apt/update":[],"disks/smart":{"attributes":[{"id":"  5","raw":"0"},{"id":"197","raw":"8 (x)"}] if "sda" in pfad else [{"id":"  5","raw":"0"}]}}[k]
    b.proxmox=pv; b.PVE_URL="https://x"; b.DIENSTE=[("Jellyfin","u")]; up=[True]
    async def dl(s,u): return up[0]
    b.dienst_laeuft=dl
    ch=MagicMock(); ch.send=AsyncMock(); b.bot.get_partial_messageable=lambda i: ch; b.bot.besitzer_id=42
    i=MagicMock(); i.channel_id=9; i.channel.send=AsyncMock(); i.channel.id=9; i.response.defer=AsyncMock(); i.followup.send=AsyncMock()
    await b.warnungen.callback(i,NS(value="an")); print(i.channel.send.call_args.args[0]); assert b.bot.warn.kanal==9
    lauf=lambda: b.StatusBot.ueberwachen.coro(b.bot)
    async def n(k):
        for _ in range(k): await lauf()
    await n(5); ch.send.assert_not_awaited()
    up[0]=False; full[0]=95; await n(2); ch.send.assert_not_awaited(); await n(4); assert ch.send.await_count==1; print(ch.send.call_args.args[0])
    neu=b.Warnungen(); neu.laden(); assert neu.kanal==9 and len(neu.aktiv)==2
    up[0]=True; full[0]=50; await n(2); assert ch.send.await_count==2; print(ch.send.call_args.args[0])
    down[0]=True; await n(3); assert "antwortet nicht" in ch.send.call_args.args[0]; down[0]=False
    ch.send.side_effect=OSError("netz weg"); await n(1); ch.send.side_effect=None; c=ch.send.await_count; await n(1); assert ch.send.await_count==c+1 and "wieder da" in ch.send.call_args.args[0]
    # Temperatur
    grad[0]=82; await n(3); assert "82 °C heiß" in ch.send.call_args.args[0]; grad[0]=78; c=ch.send.await_count; await n(3); assert ch.send.await_count==c; grad[0]=70; await n(1); assert "wieder bei 70" in ch.send.call_args.args[0]
    print([x[1:] for x in b.protokoll_lesen()][:4])
    # Bericht
    b.bot.warn.letzter_bericht=now-86400; await b.bot.morgenbericht(); k=ch.send.call_args.kwargs
    print(k["content"]); [print(f.name,"\n"+f.value) for f in k["embed"].fields]; assert "alt" not in k["embed"].fields[0].value and k["content"]
    b.bot.warn.letzter_bericht=now-86400; await b.bot.morgenbericht(); assert ch.send.call_args.kwargs["content"] is None
    down[0]=True; e,pr=await b.baue_bericht(None,now); assert len(pr)==3; down[0]=False
    await b.container_uebersicht.callback(i); print(i.followup.send.call_args.kwargs["embed"].description)
    await b.bericht.callback(i)
    await b.warnungen.callback(i,NS(value="aus")); c=ch.send.await_count; await n(4); assert ch.send.await_count==c
    assert len(b.kuerzen(["x"*100]*60,1024))<=1024
    print("WARN OK")
asyncio.run(main())
