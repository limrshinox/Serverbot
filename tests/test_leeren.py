import asyncio, sys
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

from fassade import b
import discord
P=discord.Permissions
def mk(user=P(manage_messages=True),app=P(manage_messages=True,read_message_history=True)):
    i=MagicMock(); i.permissions=user; i.app_permissions=app
    i.response.send_message=AsyncMock(); i.response.edit_message=AsyncMock(); i.edit_original_response=AsyncMock()
    i.channel.id=5; i.channel.purge=AsyncMock(return_value=[1,2,3]); return i
class _N:  # nie lesbar, Schreiben geht in eine Wegwerfdatei
    name = "befehle.json"
    def read_text(self, **k): raise OSError
    def with_name(self, n): import tempfile, pathlib; return pathlib.Path(tempfile.mkdtemp()) / n
    def __fspath__(self): import tempfile; return tempfile.mkdtemp() + "/x"
b.BEFEHLSDATEI=_N()
async def main():
    b.bot.heim_id=1
    b.VERLAUFDATEI=__import__("pathlib").Path(__import__("tempfile").mkdtemp())/"v.db"
    f=b.leeren.callback
    i=mk(user=P()); await f(i); assert "view" not in i.response.send_message.call_args.kwargs
    i=mk(app=P(manage_messages=True)); await f(i); assert "Mir fehlen" in i.response.send_message.call_args.args[0]
    i=mk(); await f(i,None); c=i.response.send_message.call_args; print(c.args[0]); i.channel.purge.assert_not_awaited()
    v=c.kwargs["view"]; b.bot.live={"5":7}
    j=mk(); await v.ja.callback(j); k=j.channel.purge.call_args.kwargs
    assert k["limit"] is None and k["before"] is j.created_at
    T=discord.MessageType
    m=lambda id=1,p=False,t=T.default: NS(id=id,pinned=p,type=t)
    assert [k["check"](x) for x in (m(),m(7),m(p=True),m(t=T.thread_starter_message),m(t=T.new_member))]==[True,False,False,False,True]
    assert "3 Nach" in j.edit_original_response.call_args.kwargs["content"] and not b.bot.wird_geleert
    j=mk(); j.channel.purge.side_effect=discord.Forbidden(NS(status=403,reason="x"),"n"); await b.LeerenBestaetigen(5).ja.callback(j)
    assert j.channel.purge.call_args.kwargs["limit"]==5 and "Mir fehlen" in j.edit_original_response.call_args.kwargs["content"] and not b.bot.wird_geleert
    j=mk(); await b.LeerenBestaetigen(5).nein.callback(j); j.channel.purge.assert_not_awaited()
    print(b.leeren.to_dict(b.bot.tree)["options"]); print("LEEREN OK")
    print(P(view_channel=True,send_messages=True,embed_links=True,manage_messages=True,read_message_history=True).value)
asyncio.run(main())
