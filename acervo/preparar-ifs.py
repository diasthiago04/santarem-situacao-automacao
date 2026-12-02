"""Converte o cache recortado do ECMWF em matrizes leves para o painel."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np
from pyproj import Transformer
from shapely.geometry import box, shape
from shapely.ops import transform, unary_union
from shapely.prepared import prep

WIDTH = HEIGHT = 59
WEST, NORTH, CELL = -57.4, .4, .1


def grid_weights(path):
    source = json.loads(path.read_text(encoding="utf-8"))
    aoi = unary_union([shape(f["geometry"]) for f in source["features"]])
    ready = prep(aoi)
    project = Transformer.from_crs(4326, "+proj=laea +lat_0=-2.438 +lon_0=-54.708 +ellps=GRS80", always_xy=True).transform
    weights = []
    for row in range(HEIGHT):
        for col in range(WIDTH):
            y, x = NORTH - row*CELL, WEST + col*CELL
            cell = box(x-CELL/2, y-CELL/2, x+CELL/2, y+CELL/2)
            weight = transform(project, aoi.intersection(cell)).area if ready.intersects(cell) else 0
            weights.append(round(weight/1e6,4))
    area = transform(project, aoi).area / 1e6
    if abs(sum(weights)-area)/area > .001:
        raise ValueError("A matriz não cobre toda a área analisada.")
    return weights


def pack(cache, weights, through=168):
    cycle = datetime.strptime(cache.name,"%Y%m%d%H").replace(tzinfo=timezone.utc)
    frames = []
    filled = np.asarray(weights) > 0
    latest = None
    bytes_read = 0
    for path in sorted(cache.glob("[0-9][0-9][0-9].json")):
        h = int(path.stem)
        if frames and h != latest + (3 if latest < 144 else 6):
            break
        if not frames and h:
            raise ValueError("O primeiro passo da rodada precisa ser +0 h.")
        body = json.loads(path.read_text(encoding="utf-8"))
        bytes_read += body["bytes"]
        fields = body["campos"]

        def field(key, unit):
            item = fields[key]
            if item["unidade"] != unit:
                raise ValueError(f"Unidade inesperada para {key}: {item['unidade']}")
            values = np.asarray(item["v"], dtype=float)
            if values.size != WIDTH*HEIGHT:
                raise ValueError(f"Tamanho incompatível em {key}")
            return values

        def encode(values, digits):
            return np.where(filled & np.isfinite(values), np.round(values,digits), None).tolist()

        t = field("2t","K")-273.15
        td = np.minimum(t,field("2d","K")-273.15)
        sat = lambda c: .6108*np.exp(17.27*c/(c+237.3))
        uv = [field(key,"m s**-1")*3.6 for key in ("10u","10v")]
        rain = np.full(t.shape,np.nan)
        gust = np.full(t.shape,np.nan)
        mx = np.full(t.shape,np.nan)
        if h:
            if fields["tp"]["inicioPasso"] != 0:
                raise ValueError(f"A chuva de +{h} h mudou de definição.")
            total = field("tp","m")*1000
            diff = total-accumulated
            # Nesta publicação, diferenças de até 0,1221 mm vêm do empacotamento GRIB.
            if np.nanmin(diff[filled]) < -.125:
                raise ValueError(f"Acumulado ECMWF inconsistente em +{h} h.")
            rain = np.maximum(diff,0)
            accumulated = np.maximum(accumulated,total)
            if "10fg" in fields:
                gust = field("10fg","m s**-1")*3.6
            max_key = "mx2t3" if h-latest == 3 else "mx2t6"
            if max_key in fields and fields[max_key]["inicioPasso"] == latest:
                mx = field(max_key,"K")-273.15
        else:
            accumulated = np.zeros(t.shape)

        values = {"chuva":encode(rain,2),"temperatura":encode(t,2),"umidade":encode(100*sat(td)/sat(t),2),
                  "u":encode(uv[0],2),"v":encode(uv[1],2),"rajada":encode(gust,2),
                  "vpd":encode(np.maximum(0,sat(t)-sat(td)),3),"solo":encode(field("vsw","m**3 m**-3"),4),
                  "maxima":encode(mx,2)}
        frames.append({"passo":h,"hora":int(cycle.timestamp())+h*3600,"inicio":latest,
                       "inicioRajada":fields.get("10fg",{}).get("inicioPasso"),"valores":values})
        latest = h
    if len(frames)<2 or latest < through:
        raise ValueError(f"Série incompleta: último passo válido +{latest} h, esperado +{through} h.")
    path = cache/"probabilidade.json"
    prob = []
    if path.exists():
        for q in json.loads(path.read_text(encoding="utf-8")):
            vals = [n if filled[i] else None for i,n in enumerate(q["v"])]
            prob.append({k:q[k] for k in ("inicio","passo","hora")} | {"valores":{"prob":vals}})
    return {"modelo":"ECMWF IFS","rodada":int(cycle.timestamp()),"atualizado":datetime.now(timezone.utc).isoformat(),
            "origem":"ECMWF Open Data · CC BY 4.0","grade":{"oeste":WEST,"norte":NORTH,"passo":CELL,
            "largura":WIDTH,"altura":HEIGHT,"pesos":weights},"bytesGrib":bytes_read,"quadros":frames,"probabilidade":prob}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cache",type=Path)
    p.add_argument("recorte",type=Path)
    p.add_argument("saida",type=Path)
    p.add_argument("--ate",type=int,default=168)
    args=p.parse_args()
    model=pack(args.cache,grid_weights(args.recorte),args.ate)
    args.saida.parent.mkdir(parents=True,exist_ok=True)
    staged=args.saida.with_suffix(".tmp")
    staged.write_text(json.dumps(model,ensure_ascii=False,separators=(",",":"),allow_nan=False),encoding="utf-8")
    staged.replace(args.saida)
    print(len(model["quadros"]),model["quadros"][-1]["passo"],model["bytesGrib"],args.saida.stat().st_size)


if __name__=="__main__":
    main()
