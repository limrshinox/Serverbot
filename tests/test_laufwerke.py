import asyncio, sys, tempfile, time
from pathlib import Path
from types import SimpleNamespace as NS
from fassade import b
import laufwerke as l, sicherung as si, ueberwachung as u
D=Path(tempfile.mkdtemp())
async def main():
    b.VERLAUFDATEI=D/"v.db"; b.WARNDATEI=D/"w.json"; b.DIENSTE=[]; b.eigene_temperatur=lambda:None
    stick=D/"stick"; ziel=stick/"overwatch"; ziel.mkdir(parents=True); si.ORDNER=D; (D/".env").write_text(f"SICHERUNG_ORDNER='{ziel}'\n")
    T=lambda d,m: NS(device=d,mountpoint=str(m)); teile=[T("/dev/mmcblk0p2","/"),T("/dev/mmcblk0p1","/boot/firmware"),T("/dev/sda1",stick)]
    l.psutil=NS(disk_partitions=lambda all: teile,disk_usage=lambda m: NS(used=41*2**20,total=15*2**30)); l.ist_usb=lambda g: True
    s=await l.stand(); assert [x.name for x in s.laufwerke]==["USB-Stick"] and s.laufwerke[0].letzte_sicherung==0 and not s.fehlt
    (ziel/"overwatch-auto-2027-01-01-030000.zip").write_text("x"); e=(await b.baue_anzeige(None)).to_dict(); f=[x for x in e["fields"] if x["name"]=="USB-Stick"][0]; print(f["value"]); assert "Letzte Sicherung: <t:" in f["value"] and "15,0 GB" in f["value"]
    teile.append(T("/dev/sdb1",D)); assert sorted(x.name for x in (await l.stand()).laufwerke)==sorted(["USB-Stick stick",f"USB-Stick {D.name}"]); teile.pop()
    # abgezogen: warnen und wieder entwarnen
    w=u.Warnungen(); teile.pop(); ziel.rename(D/"weg"); e=(await b.baue_anzeige(None)).to_dict(); assert "Nicht da" in str(e)
    for _ in range(4): await u.pruefe_werte(None,w)
    assert len([x for x in w.offen if "USB-Stick" in x])==1; (D/"weg").rename(ziel); await u.pruefe_werte(None,w); print(w.offen); assert "wieder da" in w.offen[-1]
    # haengendes Laufwerk
    l.einlesen=lambda: time.sleep(.3); alt=asyncio.wait_for; l.asyncio.wait_for=lambda c,t: alt(c,.05); s=await l.stand(); l.asyncio.wait_for=alt; assert s.fehlt and not s.laufwerke
    (D/".env").write_text(""); print("LAUFWERKE OK")
asyncio.run(main())
