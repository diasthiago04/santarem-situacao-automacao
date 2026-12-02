"""Valida a série causal, os estados temporais e a área acumulada exportada."""
import json
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from pyproj import Transformer
from shapely import union_all, make_valid
from shapely.geometry import Polygon
from shapely.ops import transform

out = Path(sys.argv[1])
rd = lambda name: json.loads((out / name).read_text(encoding="utf-8"))
reproject = Transformer.from_crs(4326, "+proj=laea +lat_0=-2.438 +lon_0=-54.708 +ellps=GRS80 +units=m", always_xy=True).transform
stats, current = rd("eventos-diarios.json"), rd("situacao.json")
assert stats and stats[-1]["dia"] == datetime.fromtimestamp(current["referencia"], ZoneInfo("America/Belem")).date().isoformat()
ids = [set() for _ in range(4)]
prior = 0
merges = 0
for i, s in enumerate(stats):
    day = (date(2026, 8, 1) + timedelta(days=i))
    assert s["dia"] == day.isoformat()
    end = min(current["referencia"], datetime.combine(day+timedelta(days=1), time(), ZoneInfo("America/Belem")).timestamp())
    frame = rd(f"evolucao/{day}.json")
    for e in frame["eventos"]:
        ids[e["c"]].add(e["id"])
    for source, target in frame["fusoes"]:
        merges += 1
        for group in ids:
            if source in group:
                group.remove(source)
                group.add(target)
    assert list(map(len, ids)) == s["eventosClasse"]
    assert len(set.union(*ids)) == s["eventos"]
    assert s["area"] >= prior and abs(sum(s["areaClasse"]) - s["area"]) < 1e-8
    prior = s["area"]
    state = rd(f"ativos/{day}.json")
    known = set.union(*ids)
    assert all((t < end or t == end == current["referencia"]) and e in known and end-t <= 72*3600 for t, _, _, _, e in state["focos"])
    assert all((t < end or t == end == current["referencia"]) and e in known and label == ("ativo" if end-t <= 24*3600 else "observacao" if end-t <= 72*3600 else "semRecente") for e, t, label in state["eventos"])

def dissolved(polys):
    return union_all([make_valid(transform(reproject, Polygon(p[0], p[1:]))) for p in polys])

acc, recent = dissolved(current["acumulada"]), dissolved(current["p"])
assert abs(acc.area/1e6 - stats[-1]["area"]) < 1e-4
assert recent.difference(acc).area < 30
assert all(d["area"] >= 0 for d in stats)
print({"dias":len(stats),"fusoes":merges,"ultimo":stats[-1],"recente_km2":recent.area/1e6,
       "fora_m2":recent.difference(acc).area,"situacoes":{label: sum(s[2]==label for s in current["eventos"]) for label in ("ativo","observacao","semRecente")}})
