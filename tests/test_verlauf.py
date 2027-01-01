import asyncio,sys,tempfile,time,math,random
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock
sys.path.insert(0,str(__import__("pathlib").Path(__file__).resolve().parent.parent/"status-bot"))
import bot as b
class _N:
    def read_text(s,**k): raise OSError
    def write_text(s,*a,**k): pass
b.BEFEHLSDATEI=_N()
async def main():
    b.VERLAUFDATEI=Path(tempfile.mkdtemp())/"v.db"
    i=MagicMock(); i.response.defer=AsyncMock(); i.followup.send=AsyncMock()
    await b.verlauf.callback(i,None); assert "noch keine" in i.followup.send.call_args.args[0]
    b.hole_status=AsyncMock(return_value=b.Status(1,20,4,16,1,2))
    for _ in range(3): await b.StatusBot.aufzeichnen.coro(b.bot)
    d=b.verlauf_lesen(86400); assert len(d)==3 and d[0][1:]==(20,25)
    Path("/tmp/kurz.png").write_bytes(b.male_verlauf(d,1).read())
    now=time.time(); random.seed(1)
    with b.closing(b.verlauf_db()) as db, db:
        db.execute("insert into werte values(?,?,?,?)",(now-50,"andere",99,99))
        db.execute("insert into werte values(?,?,?,?)",(now-9*86400,b.QUELLE,99,99))
        for m in range(7*1440):
            if 500<m<620: continue
            c=8+random.random()*8+(55 if 200<m%1440<290 else 0)
            db.execute("insert into werte values(?,?,?,?)",(now-m*60-5,b.QUELLE,c,42+8*math.sin(m/300)))
    await b.StatusBot.aufzeichnen.coro(b.bot)
    with b.closing(b.verlauf_db()) as db: assert db.execute("select count(*) from werte where zeit<?",(now-8.5*86400,)).fetchone()[0]==0
    for t in (1,7):
        i.followup.send.reset_mock(); await b.verlauf.callback(i,NS(value=t)); f=i.followup.send.call_args.kwargs["file"]
        Path(f"/tmp/v{t}.png").write_bytes(f.fp.read())
    print("VERLAUF OK")
asyncio.run(main())
