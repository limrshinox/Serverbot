import asyncio, sys, tempfile, json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

from fassade import b
import discord
class _N:  # nie lesbar, Schreiben geht in eine Wegwerfdatei
    name = "befehle.json"
    def read_text(self, **k): raise OSError
    def with_name(self, n): import tempfile, pathlib; return pathlib.Path(tempfile.mkdtemp()) / n
    def __fspath__(self): import tempfile; return tempfile.mkdtemp() + "/x"
b.BEFEHLSDATEI=_N()
async def main():
    D=Path(tempfile.mkdtemp()); b.VERLAUFDATEI=D/"v"; b.HEIMDATEI=D/"h"; b.MERKDATEI=D/"l"; b.WARNDATEI=D/"w"; b.SERVERDATEI=D/"srv"; b.PVE_URL="https://x"
    b.SOUNDORDNER=D/"s"; B=b.bot; b.web.starten=AsyncMock(return_value=None); B.application_info=AsyncMock(return_value=NS(team=None,owner=NS(id=42),flags=NS(gateway_guild_members=False,gateway_guild_members_limited=False)))
    for l in ("aktualisieren","ueberwachen","aufzeichnen","lebenszeichen","pi_updates_melden","version_melden","nachts_sichern"): setattr(B,l,MagicMock())
    ch={5:NS(guild=NS(id=11)),6:NS(guild=NS(id=22))}; B.get_channel=lambda i:ch.get(i)
    T=type(B); T.application_id=9; T.user=property(lambda s:"x")
    syncs=[]
    async def sync(guild=None): syncs.append((guild and guild.id, sorted(c.name for c in B.tree.get_commands(guild=guild))))
    B.tree.sync=sync
    G=[NS(id=11,name="A"),NS(id=22,name="B")]; T.guilds=property(lambda s:G)
    await B.setup_hook(); await B.http_session.close(); assert not syncs
    # zwei Server, kein Hinweis: nichts vom Homelab irgendwo
    await B.on_ready(); print(syncs); A=sorted(b.UEBERALL|{"aidaa","uganda"}); assert syncs==[(11,A),(22,A),(None,[])] and B.heim_id is None and not B.ist_daheim(5)
    # Hinweis durch Live-Anzeige
    B.live={"5":1}; assert B.heim_vermuten()==11; B.live={"5":1,"6":2}; assert B.heim_vermuten() is None
    G.pop(); assert B.heim_vermuten()==11; B.gemeldet=False; syncs.clear(); await B.on_ready(); assert json.loads(b.HEIMDATEI.read_text())=={"id":11}
    print(syncs); assert syncs[0][0]==11 and len(syncs[0][1])==12+len(A) and syncs[1]==(None,[])
    G.append(NS(id=22,name="B")); syncs.clear(); await B.on_guild_join(G[1]); assert B.heim_id==11 and syncs==[(22,A)]
    # Sperre
    async def chk(n,g,t=discord.InteractionType.application_command):
        i=MagicMock(); i.data={"name":n}; i.guild_id=g; i.type=t; i.response.send_message=AsyncMock(); return await B.tree.interaction_check(i), i.response.send_message.await_count
    assert await chk("status",11)==(True,0) and await chk("status",22)==(False,1) and await chk("leeren",22)==(True,0) and await chk("container-stop",None)==(False,1)
    assert await chk("backup",22,discord.InteractionType.autocomplete)==(False,0) and await chk("neu-spaeter",22)==(False,1)
    # Live nur daheim
    m=MagicMock(); m.edit=AsyncMock(); w=[]; B.get_partial_messageable=lambda i:(w.append(i),NS(get_partial_message=lambda n:m))[1]
    b.baue_anzeige=AsyncMock(); await b.StatusBot.aktualisieren.coro(B); assert w==[5]
    # Wechsel
    syncs.clear(); B.warn.kanal=5; await B.heim_setzen(22); print([(g,len(c)) for g,c in syncs]); assert B.live=={"6":2} and B.warn.kanal is None and syncs[0]==(11,A) and syncs[1][0]==22 and len(syncs[1][1])==12+len(A)
    # Funktionen pro Server
    B.server_setzen(11,aus=["moderation","sounds"]); syncs.clear(); await B.befehle_anmelden(); n=dict(syncs)[11]; print(n); assert "kick" not in n and "leeren" not in n and "aidaa" not in n and "hilfe" in n and "umfrage" in n and "kick" in dict(syncs)[22]
    assert await chk("kick",11)==(False,1) and await chk("aidaa",11)==(False,1) and await chk("aidaa",22)==(True,0) and await chk("umfrage",11)==(True,0) and await chk("status",22)==(True,0)
    B.server_setzen(11,aus=["begruessung","rollen"]); mi=MagicMock(); mi.bot=False; mi.guild.id=11; B.server["11"]["willkommen_kanal"]=5; await B.on_member_join(mi); mi.guild.get_channel.assert_not_called()
    i=MagicMock(); i.guild_id=11; i.response.send_message=AsyncMock(); await b.RollenKnopf(1).callback(i); assert "ausgeschaltet" in i.response.send_message.call_args.args[0]
    B.server_setzen(11,aus=None); assert B.hat_befehl(11,"willkommen")
    # Ein gesperrter Server haelt die anderen nicht auf
    async def s2(guild=None):
        if guild and guild.id==11: raise discord.Forbidden(NS(status=403,reason="x"),"n")
        syncs.append(guild and guild.id)
    syncs.clear(); B.tree.sync=s2; await B.befehle_anmelden(); assert syncs==[22,None]
    print(B.einladung()); print("HEIM OK")
asyncio.run(main())
