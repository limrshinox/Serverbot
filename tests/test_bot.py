import asyncio, hashlib, json, ssl, subprocess, sys, tempfile, os
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import aiohttp, discord
from aiohttp import web
from fassade import b


class _N:  # nie lesbar, Schreiben geht in eine Wegwerfdatei
    name = "befehle.json"
    def read_text(self, **k): raise OSError
    def with_name(self, n): import tempfile, pathlib; return pathlib.Path(tempfile.mkdtemp()) / n
    def __fspath__(self): import tempfile; return tempfile.mkdtemp() + "/x"
b.BEFEHLSDATEI=_N()
async def main():
    b.bot.heim_id=1
    b.VERLAUFDATEI=__import__("pathlib").Path(__import__("tempfile").mkdtemp())/"v.db"
    d = tempfile.mkdtemp()
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", d + "/k", "-out", d + "/c", "-days", "1", "-subj", "/CN=pve"], check=True, capture_output=True)
    fp = subprocess.run(["openssl", "x509", "-in", d + "/c", "-noout", "-fingerprint", "-sha256"], capture_output=True, text=True).stdout.strip().split("=")[1]
    seen = {}
    async def node(r):
        seen["auth"] = r.headers.get("Authorization")
        return web.json_response({"data": {"uptime": 273900, "cpu": 0.234, "memory": {"used": 6 * 2**30, "total": 16 * 2**30}, "rootfs": {"used": 20 * 2**30, "total": 230 * 2**30}}})
    async def ok(r): return web.Response(text="ok")
    async def bad(r): return web.Response(status=503)
    app = web.Application(); app.router.add_get("/api2/json/nodes/pve/status", node); app.router.add_get("/ok", ok); app.router.add_get("/bad", bad)
    run = web.AppRunner(app); await run.setup()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(d + "/c", d + "/k")
    await web.TCPSite(run, "127.0.0.1", 8906, ssl_context=ctx).start()
    await web.TCPSite(run, "127.0.0.1", 8907).start()
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as s:
        e = await b.baue_anzeige(s); print("LOKAL", json.dumps(e.to_dict(), ensure_ascii=False)); assert "🟢" in e.title
        b.DIENSTE = b.lies_dienste("Jellyfin=http://127.0.0.1:8907/ok?a=1; Foto=http://127.0.0.1:8907/bad; X=http://127.0.0.1:1; ;kaputt; Y=quatsch")
        b.PVE_URL, b.PVE_NODE, b.PVE_TOKEN, b.PVE_FINGERPRINT = "https://127.0.0.1:8906", "pve", "u@pve!bot=x", fp
        e = await b.baue_anzeige(s); print("PVE", json.dumps(e.to_dict(), ensure_ascii=False))
        assert e.fields[0].value == "3 Tage 4 Std. 5 Min.\n🐶 In Hundejahren: 22 Tage 4 Std. 35 Min.\n🐱 In Katzenjahren: 47 Tage 13 Std. 15 Min." and seen["auth"] == "PVEAPIToken=u@pve!bot=x"
        assert e.fields[-1].value == "🟢 Jellyfin\n🔴 Foto\n🔴 X\n🔴 Y"
        b.PVE_FINGERPRINT = "00" * 32; seen.clear()
        e = await b.baue_anzeige(s); assert "🔴" in e.title and not seen, "falscher Fingerabdruck"
        b.PVE_FINGERPRINT = fp
        # Befehle + Live-Schleife
        b.MERKDATEI = Path(d) / "live.json"; b.bot.http_session = s
        it = MagicMock(); it.response.defer = AsyncMock(); it.followup.send = AsyncMock(); it.channel.send = AsyncMock(return_value=NS(id=7)); it.channel_id = 5
        await b.status.callback(it); assert it.followup.send.await_count == 1
        await b.live.callback(it); assert json.loads(b.MERKDATEI.read_text()) == {"5": 7}
        msg = MagicMock(); msg.edit = AsyncMock(); ch = MagicMock(); ch.get_partial_message.return_value = msg
        b.bot.get_partial_messageable = lambda i: ch
        await b.StatusBot.aktualisieren.coro(b.bot); assert msg.edit.await_count == 1 and b.bot.live
        msg.edit.side_effect = discord.NotFound(NS(status=404, reason="x"), "weg")
        await b.StatusBot.aktualisieren.coro(b.bot); assert b.bot.live == {}
    print([c.to_dict(b.bot.tree)["name"] for c in b.bot.tree.get_commands()])
    await run.cleanup(); print("ALLES OK")

asyncio.run(main())
