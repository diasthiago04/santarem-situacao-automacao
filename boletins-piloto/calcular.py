import argparse
import base64
from collections import defaultdict
from datetime import date, datetime, time, timedelta
import json
import os
from pathlib import Path
import re
from xml.etree import ElementTree as ET
import zlib
from zoneinfo import ZoneInfo

import numpy as np
from pyproj import Transformer
from shapely import intersects_xy, make_valid, union_all
from shapely.geometry import Polygon, shape
from shapely.ops import transform
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parents[1]
LOCAL = Path(os.environ.get("PAINEL_DADOS", ROOT / ".local")).resolve()
ASSETS = LOCAL / "homologacao-assets"
EVENTS = LOCAL / "eventos-causais"
TZ = ZoneInfo("America/Belem")
PROJECT = Transformer.from_crs(4326, "+proj=laea +lat_0=-2.438 +lon_0=-54.708 +ellps=GRS80", always_xy=True).transform


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def projected(geom):
    return make_valid(transform(PROJECT, make_valid(geom)))


def decode_polygons(pieces):
    return union_all([projected(Polygon(poly[0], poly[1:])) for piece in pieces for poly in piece if poly])


def sectors(path):
    result = {}
    for item in ET.parse(path).findall(".//{*}Placemark"):
        field = item.find(".//{*}SimpleData[@name='Nome']")
        name = field.text if field is not None else item.findtext("{*}name")
        polygons = []
        for poly in item.findall(".//{*}Polygon"):
            def ring(boundary):
                return [tuple(map(float, p.split(",")[:2])) for p in boundary.findtext(".//{*}coordinates").split()]
            polygons.append(Polygon(ring(poly.find("{*}outerBoundaryIs")), [ring(p) for p in poly.findall("{*}innerBoundaryIs")]))
        if not name or not polygons:
            raise ValueError("Setor sem nome ou polígono.")
        result.setdefault(name, []).extend(polygons)
    if not result:
        raise ValueError("Nenhum setor encontrado.")
    return {k: union_all([make_valid(p) for p in v]) for k, v in result.items()}


def stamp(value):
    return datetime.fromtimestamp(value, TZ).isoformat()


def grid(g, geometry):
    i = np.arange(g["largura"] * g["altura"])
    x = g["oeste"] + (i % g["largura"]) * g["passo"]
    y = g["norte"] - (i // g["largura"]) * g["passo"]
    return np.cos(np.deg2rad(y)) * intersects_xy(geometry, x, y)


def risk(values, weights):
    values = np.asarray(values, dtype=float)
    valid = np.isfinite(values) & (weights > 0)
    total = weights[valid].sum()
    if not total:
        return None
    return {
        "alto_pct": float(weights[valid & (values > .7) & (values <= .95)].sum() * 100 / total),
        "critico_pct": float(weights[valid & (values > .95)].sum() * 100 / total),
        "cobertura_pct": float(100 * total / weights.sum()),
    }


def weather(ifs, geometry, end):
    weights = grid(ifs["grade"], geometry)
    rows = []
    for q in ifs["quadros"]:
        if not end < q["hora"] <= end + 86400:
            continue
        v = {k: np.asarray(a, dtype=float) for k, a in q["valores"].items()}
        def mean(array):
            valid = np.isfinite(array) & (weights > 0)
            return float(np.average(array[valid], weights=weights[valid])) if valid.any() else None
        def peak(array):
            valid = np.isfinite(array) & (weights > 0)
            return float(array[valid].max()) if valid.any() else None
        u, w = mean(v["u"]), mean(v["v"])
        rows.append({
            "hora": stamp(q["hora"]),
            "chuva_mm": mean(v["chuva"]) if q["inicio"] is not None and ifs["rodada"] + q["inicio"] * 3600 >= end else None,
            "temperatura_c": mean(v["temperatura"]),
            "umidade_pct": mean(v["umidade"]),
            "vento_kmh": mean(np.hypot(v["u"], v["v"])),
            "vento_de_graus": (float(np.degrees(np.arctan2(-u, -w))) + 360) % 360 if u is not None and w is not None and np.hypot(u, w) >= .15 else None,
            "rajada_max_kmh": peak(v["rajada"]),
        })
    return rows


def main():
    p = argparse.ArgumentParser()
    p.add_argument("data", type=date.fromisoformat)
    p.add_argument("setores", type=Path)
    p.add_argument("saida", type=Path)
    a = p.parse_args()
    day = a.data.isoformat()
    start = datetime.combine(a.data, time(), TZ).timestamp()
    end = start + 86400
    source = read(ASSETS / "dados/situacao.json")["focos"]
    lot = datetime.fromisoformat(source["lote"]).timestamp()
    if lot < end or not all(datetime.fromtimestamp(t, ZoneInfo("UTC")).date().isoformat() in source["dias_utc"] for t in (start,end-1)):
        raise ValueError("A captura não cobre o dia solicitado.")
    points = [r for r in source["pontos"] if start <= r[0] < end]
    points.sort()
    x = np.array([r[2] for r in points])
    y = np.array([r[1] for r in points])
    six = np.array([r[0] >= end - 21600 for r in points], dtype=bool)

    encoded = re.search(r'"([^"]+)"', (ASSETS/"camadas.js").read_text(encoding="utf-8"))[1]
    features = json.loads(zlib.decompress(base64.b64decode(encoded)))["features"]
    aoi = make_valid(shape(next(f for f in features if f["properties"]["tipo"] == "recorte")["geometry"]))
    by_name = {}
    for f in features:
        tipo, nome = f["properties"].get("tipo"), f["properties"].get("nome")
        if tipo in {"uc", "ti"} and nome and f.get("geometry"):
            geom = make_valid(shape(f["geometry"])).intersection(aoi)
            by_name[(tipo, nome)] = union_all([by_name[(tipo, nome)], geom]) if (tipo, nome) in by_name else geom
    uc = union_all([g for (k, _), g in by_name.items() if k == "uc"])
    ti = union_all([g for (k, _), g in by_name.items() if k == "ti"])
    classes = {"UC federal": uc.difference(ti), "Terra indígena": ti.difference(uc),
               "UC e TI": uc.intersection(ti), "Demais áreas": aoi.difference(uc.union(ti))}
    sec = {k: g.intersection(aoi) for k, g in sectors(a.setores).items()}
    archive = read(EVENTS/"evolucao"/f"{day}.json")
    active = read(EVENTS/"ativos"/f"{day}.json")
    increments = decode_polygons(read(EVENTS/"perimetros"/f"{day}.json"))
    by_event = defaultdict(list)
    for event in archive["eventos"]:
        by_event[event["id"]].extend(event["p"])
    geoms = {k: decode_polygons(parts) for k, parts in by_event.items()}
    ids = list(geoms)
    tree = STRtree(list(geoms.values()))
    detections = defaultdict(list)
    for t, _, _, _, eid in active["focos"]:
        if end-72*3600 <= t < end:
            detections[eid].append(t)
    model = read(LOCAL/"meteorologia"/"ifs.json")
    if model["rodada"] >= end:
        raise ValueError("A rodada IFS deve preceder o fechamento.")
    inpe = read(ASSETS/"meteorologia"/"inpe.json")
    observed = inpe["produtos"]["observado"]
    if observed["validade"] != day:
        raise ValueError("A grade observada do INPE tem outra data.")

    def summarize(geometry):
        mask = intersects_xy(geometry, x, y)
        pr = projected(geometry)
        idset = {ids[i] for i in tree.query(pr, predicate="intersects") if geoms[ids[i]].intersection(pr).area > 0}
        return {"area_km2": pr.area/1e6, "focos_24h": int(mask.sum()), "focos_6h": int((mask & six).sum()),
                "eventos": len(idset), "influencia_nova_km2": increments.intersection(pr).area/1e6,
                "risco": risk(observed["valores"], grid(inpe["grade"], geometry))}

    rows_sec = {k: {**summarize(g), "protegidas": summarize(g.intersection(uc.union(ti)))} for k, g in sec.items()}
    fora_setores = summarize(aoi.difference(union_all(list(sec.values()))))
    rows_uc = [{"tipo": k, "nome": n, **summarize(g)} for (k, n), g in by_name.items() if not g.is_empty]
    rows_uc = sorted([r for r in rows_uc if r["focos_24h"] or r["eventos"]], key=lambda r: (-r["focos_24h"], r["nome"]))
    geom_sec = {k: projected(g) for k, g in sec.items()}
    geom_uc = {n: projected(g) for (k, n), g in by_name.items() if not g.is_empty}
    events = []
    for id_, geom in geoms.items():
        times = detections[id_]
        active_days = len({datetime.fromtimestamp(t, TZ).date() for t in times})
        events.append({"id": id_, "dias_detectados_72h": active_days,
                       "focos_causais_24h": sum(start <= t < end for t in times),
                       "ultima_deteccao": stamp(max(times)) if times else None,
                       "influencia_dia_km2": geom.area/1e6, "frente_km": None})
    events.sort(key=lambda r: (-r["influencia_dia_km2"], -r["dias_detectados_72h"], r["id"]))
    for event in events[:8]:
        geom = geoms[event["id"]]
        event["setores"] = [n for n, g in geom_sec.items() if geom.intersection(g).area > 0]
        event["areas_protegidas"] = [{"nome": n, "area_km2": geom.intersection(g).area/1e6}
                                     for n, g in geom_uc.items() if geom.intersects(g) and geom.intersection(g).area > 0]
    daily = read(EVENTS/"eventos-diarios.json")
    prev = next(r for r in daily if r["dia"] == (a.data-timedelta(days=1)).isoformat())
    current = next(r for r in daily if r["dia"] == day)
    total = summarize(aoi)
    total["focos_24h"] = len(points)
    total["focos_6h"] = int(six.sum())
    total["influencia_acumulada_km2"] = current["area"]
    result = {
        "dia": day, "inicio": stamp(start), "fim_exclusivo": stamp(end),
        "focos_lote": stamp(lot), "focos_coleta": datetime.fromisoformat(source["atualizado"]).astimezone(TZ).isoformat(),
        "total": total, "setores": rows_sec, "fora_setores": fora_setores, "classes": {k: summarize(g) for k, g in classes.items()},
        "areas_protegidas": rows_uc, "eventos": events[:8], "frentes_disponiveis": False,
        "ifs_rodada": stamp(model["rodada"]), "ifs_processado": datetime.fromisoformat(model["atualizado"]).astimezone(TZ).isoformat(),
        "previsao": {k: weather(model,g,end) for k,g in {"Toda a área": aoi,**sec}.items()},
        "inpe_validade": observed["validade"],
    }
    if abs(total["influencia_nova_km2"]-(current["area"]-prev["area"]))>.05:
        raise ValueError("Área diária diverge do agregado do acervo.")
    a.saida.write_text(json.dumps(result, ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")

if __name__ == "__main__":
    main()
