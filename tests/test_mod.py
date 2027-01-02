import asyncio, sys, tempfile, json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

from fassade import b
import discord
from functools import total_ordering
P=discord.Permissions
@total_ordering
class R:
    def __init__(s,i,pos,perm=P(),managed=False,g=None): s.id,s.pos,s.permissions,s.managed,s.name,s.guild,s.mention=i,pos,perm,managed,f"R{i}",g,f"<@&{i}>"
    def is_default(s): return s.pos==0
    def __eq__(s,o): return s.id==o.id
    def __hash__(s): return s.id
    def __lt__(s,o): return s.pos<o.pos
G=MagicMock(); G.id=22; G.owner_id=1; G.name="Gilde"; G.member_count=7
rb=R(50,50,g=G); rl=R(10,10,g=G); rh=R(60,60,g=G); rm=R(20,20,P(kick_members=True),g=G); rx=R(11,5,managed=True,g=G); mod=R(30,30,g=G)
def M(i,top,**k):
    m=MagicMock(spec=["id","top_role","guild","mention","bot","roles","add_roles","remove_roles","timeout","send","guild_permissions"]); m.id,m.top_role,m.guild,m.mention,m.bot=i,top,G,f"<@{i}>",False; m.roles=[]; m.guild_permissions=P()
    for x in("add_roles","remove_roles","timeout","send"): setattr(m,x,AsyncMock())
    return m
G.me=M(99,rb); G.me.guild_permissions=P(manage_roles=True,kick_members=True,ban_members=True,moderate_members=True)
G.get_role=lambda i:{r.id:r for r in(rl,rh,rm,rx)}.get(i); G.kick=AsyncMock(); G.ban=AsyncMock(); G.unban=AsyncMock()
kan=MagicMock(); kan.id=5; kan.mention="<#5>"; kan.send=AsyncMock(); kan.permissions_for=lambda m:P(view_channel=True,send_messages=True,embed_links=True); G.get_channel=lambda i: kan if i==5 else None
def I(u=None,perm=P.all()):
    i=MagicMock(); i.user=u or M(2,mod); i.permissions=perm; i.user.guild_permissions=perm; i.guild=G; i.guild_id=22; i.channel.send=AsyncMock()
    i.response.send_message=AsyncMock(); i.response.edit_message=AsyncMock(); i.response.defer=AsyncMock(); i.followup.send=AsyncMock(); return i
T=lambda i:i.response.send_message.call_args.args[0]
class _N:  # nie lesbar, Schreiben geht in eine Wegwerfdatei
    name = "befehle.json"
    def read_text(self, **k): raise OSError
    def with_name(self, n): import tempfile, pathlib; return pathlib.Path(tempfile.mkdtemp()) / n
    def __fspath__(self): import tempfile; return tempfile.mkdtemp() + "/x"
b.BEFEHLSDATEI=_N()
async def main():
    D=Path(tempfile.mkdtemp()); b.VERLAUFDATEI=D/"v"; b.SERVERDATEI=D/"server.json"; B=b.bot
    # Rollenregeln
    assert b.rolle_problem(rl) is None and "über meiner" in b.rolle_problem(rh) and "Moderationsrechte" in b.rolle_problem(rm) and b.rolle_problem(rx)
    i=I(); await b.autorolle.callback(i,rm); assert "Moderationsrechte" in T(i); i=I(M(3,R(1,3))); await b.autorolle.callback(i,rl); assert "über deiner" in T(i)
    i=I(perm=P()); await b.autorolle.callback(i,rl); assert "brauchst du das Recht" in T(i) and not B.server
    i=I(); await b.autorolle.callback(i,rl); assert "Intent" in T(i)
    i=I(); await b.willkommen_an.callback(i,kan,"Hi {name} auf {server}, Nr. {anzahl} @everyone"); print(T(i))
    assert json.loads(b.SERVERDATEI.read_text())["22"]=={"autorolle":10,"willkommen_kanal":5,"willkommen_text":"Hi {name} auf {server}, Nr. {anzahl} @everyone"}
    n=M(7,R(0,0)); await B.on_member_join(n); n.add_roles.assert_awaited(); k=kan.send.call_args.kwargs; assert k["allowed_mentions"].everyone is False and "<@7>" in k["content"]
    n.guild=NS(id=33,get_role=lambda i:None,get_channel=lambda i:None,name="x"); c=kan.send.await_count; await B.on_member_join(n); assert kan.send.await_count==c
    # Rollenknopf
    i=I(); await b.rollenauswahl.callback(i,"Waehle\\nhier",rl,rl); v=i.channel.send.call_args.kwargs["view"]; assert len(v.children)==1 and v.is_persistent() and "\n" in i.channel.send.call_args.args[0]
    i=I(); await b.rollenauswahl.callback(i,"x",rl,rm); assert not i.channel.send.await_count
    u=M(8,R(0,0)); i=I(u,P()); await b.RollenKnopf(10).callback(i); u.add_roles.assert_awaited(); u.roles=[rl]; await b.RollenKnopf(10).callback(I(u,P())); u.remove_roles.assert_awaited()
    u=M(8,R(0,0)); await b.RollenKnopf(20).callback(I(u,P())); u.add_roles.assert_not_awaited()
    # Rangfolge
    for ziel,txt in ((M(2,mod),"dir selbst"),(G.me,"bei mir"),(M(1,rl),"Besitzer"),(M(4,mod),"als du"),):
        i=I(); await b.kick.callback(i,ziel); assert txt in T(i),T(i)
    i=I(M(1,rl)); await b.kick.callback(i,M(4,rh)); assert "als ich" in T(i)
    await b.modlog.callback(I(),kan); opfer=M(4,rl); i=I(); await b.bann.callback(i,opfer,"Spam"); v=i.response.send_message.call_args.kwargs["view"]; G.ban.assert_not_awaited()
    j=I(perm=P()); await v.ja.callback(j); G.ban.assert_not_awaited(); j=I(); await v.ja.callback(j); G.ban.assert_awaited(); assert G.ban.call_args.kwargs["delete_message_seconds"]==0; print(kan.send.call_args.kwargs["embed"].to_dict()["description"][:60])
    await b.ModBestaetigen(opfer,"kick",None).ja.callback(I()); G.kick.assert_awaited()
    i=I(); await b.timeout.callback(i,opfer,NS(name="1 Stunde",value=60)); opfer.timeout.assert_awaited(); print(T(i)); await b.timeout.callback(I(),opfer,NS(name="Aufheben",value=0)); assert opfer.timeout.call_args.args[0] is None
    for x in(1,2): i=I(); await b.verwarnen.callback(i,opfer,"laut")
    print(i.followup.send.call_args.args[0]); i=I(); await b.verwarnungen.callback(i,opfer); assert i.response.send_message.call_args.kwargs["embed"].description.count("laut")==2
    i=I(); i.guild_id=33; await b.verwarnungen.callback(i,opfer); assert i.response.send_message.call_args.kwargs["embed"].description=="Keine."
    i=I(); await b.verwarnungen.callback(i,opfer,True); assert "2 Verw" in T(i)
    await b.entbannen.callback(I(),"123"); G.unban.assert_awaited(); i=I(); await b.entbannen.callback(i,"abc"); assert "Liste" in T(i)
    i=I(); await b.umfrage.callback(i,"Pizza?","Ja","Nein"); print(i.response.send_message.call_args.kwargs["poll"]._to_dict())
    B.heim_id=11; i=I(perm=P()); await b.hilfe.callback(i); d=i.response.send_message.call_args.kwargs["embed"].description; print(d); assert "kick" not in d
    # Intent
    for an in(False,True):
        B.http_session=None; b.web.starten=AsyncMock(return_value=None); b.HEIMDATEI=D/"h"; b.MERKDATEI=D/"l"; b.WARNDATEI=D/"w"; B.application_info=AsyncMock(return_value=NS(team=None,owner=NS(id=1),flags=NS(gateway_guild_members=False,gateway_guild_members_limited=an)))
        for l in ("aktualisieren","ueberwachen","aufzeichnen","lebenszeichen","pi_updates_melden","version_melden","nachts_sichern"): setattr(B,l,MagicMock())
        b.SOUNDORDNER=D/"s"; [B.tree.add_command(c) for c in B.allgemeine_befehle]; await B.setup_hook(); await B.http_session.close(); assert B.intents.members is an and B.intents.guilds
    print("MOD OK")
asyncio.run(main())
