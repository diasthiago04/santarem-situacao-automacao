"""Recorta a previsão de superfície IFS 0,1° publicada pelo ECMWF."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess

import numpy as np
import eccodes as ec

DEFAULT = "https://data.ecmwf.int/forecasts"
CAMPOS = {"2t", "2d", "10u", "10v", "10fg", "tp", "vsw", "mx2t3", "mx2t6"}
X0, Y0, WIDTH, HEIGHT = 1226, 896, 59, 59


def request(url, byte_range=None):
    curl = str(Path(os.environ["SystemRoot"]) / "System32" / "curl.exe") if os.name == "nt" else "curl"
    cmd = [curl, "--fail", "--silent", "--show-error", "--location",
           "--retry", "2", "--max-time", "65", "--write-out", "%{http_code}"]
    if byte_range:
        cmd += ["--range", byte_range]
    res = subprocess.run([*cmd, url], capture_output=True)
    wanted = b"206" if byte_range else b"200"
    if res.returncode or res.stdout[-3:] != wanted:
        raise RuntimeError(f"HTTP {res.stdout[-3:].decode(errors='replace')} para {url}")
    return res.stdout[:-3]


def crop(payload, cycle, step):
    if payload[:4] != b"GRIB" or payload[-4:] != b"7777":
        raise ValueError("Mensagem GRIB2 inválida.")
    g = ec.codes_new_from_message(payload)
    try:
        get = lambda key: ec.codes_get(g, key)
        grid = tuple(get(k) for k in ("Ni", "Nj", "latitudeOfFirstGridPointInDegrees",
                                     "longitudeOfFirstGridPointInDegrees", "iDirectionIncrementInDegrees",
                                     "jDirectionIncrementInDegrees", "jScansPositively",
                                     "iScansNegatively", "jPointsAreConsecutive", "alternativeRowScanning"))
        if grid != (3600,1801,90.,180.,.1,.1,0,0,0,0):
            raise ValueError(f"Grade diferente de 0,1°: {grid}")
        if get("dataDate") != int(cycle.strftime("%Y%m%d")) or get("dataTime") != cycle.hour*100 or get("endStep") != step:
            raise ValueError("Rodada ou validade divergente no GRIB.")
        data = ec.codes_get_values(g).reshape(1801,3600)[Y0:Y0+HEIGHT,X0:X0+WIDTH].copy()
        if get("bitmapPresent"):
            data[data == get("missingValue")] = np.nan
        return data, get("units"), get("startStep")
    finally:
        ec.codes_release(g)


def prepare(cycle, base, step, out):
    cache = out / f"{step:03}.json"
    if cache.exists():
        return
    root = (f"{base}/{cycle:%Y%m%d}/{cycle:%H}z/ifs/0p1/oper/"
            f"{cycle:%Y%m%d%H}0000-{step}h-oper-fc-sfc")
    index = [json.loads(row) for row in request(root+".index").splitlines()]
    selected = {r["param"]: r for r in index if r["param"] in CAMPOS and
                (r["param"] != "vsw" or r.get("levelist") == "1")}
    required = {"2t", "2d", "10u", "10v", "vsw"} | ({"tp"} if step else set())
    if step == 0:
        selected = {k: v for k, v in selected.items() if k in required}
    if required - selected.keys():
        raise ValueError(f"Campos obrigatórios ausentes em +{step} h: {required-selected.keys()}")
    fields = {}
    total = 0
    for key, entry in selected.items():
        offset, size = entry["_offset"], entry["_length"]
        payload = request(root+".grib2", f"{offset}-{offset+size-1}")
        if len(payload) != size:
            raise ValueError(f"Intervalo truncado: {key} +{step} h")
        data, units, template = crop(payload, cycle, step)
        values = np.where(np.isfinite(data), np.round(data, 7), None).ravel().tolist()
        fields[key] = {"unidade": units, "inicioPasso": template, "v": values}
        total += size
    tmp = cache.with_suffix(".tmp")
    tmp.write_text(json.dumps({"campos":fields,"bytes":total},separators=(",",":"),allow_nan=False), encoding="utf-8")
    tmp.replace(cache)
    print(f"+{step} h · {total} bytes", flush=True)


def probabilities(cycle, base, out):
    if (out/"probabilidade.json").exists():
        return
    root=(f"{base}/{cycle:%Y%m%d}/{cycle:%H}z/ifs/0p1/enfo/"
          f"{cycle:%Y%m%d%H}0000-240h-enfo-ep-sfc")
    index=[json.loads(row) for row in request(root+".index").splitlines()]
    selected=[]
    for row in index:
        if row["param"]!="tpg1" or "-" not in row["step"]:
            continue
        start,end=map(int,row["step"].split("-"))
        if end-start==24 and end<=168:
            selected.append((start,end,row))

    def frame(item):
        start,end,row=item
        offset,size=row["_offset"],row["_length"]
        raw=request(root+".grib2",f"{offset}-{offset+size-1}")
        if len(raw)!=size:
            raise ValueError("Intervalo probabilístico truncado.")
        values,unit,first=crop(raw,cycle,end)
        if unit!="%" or first!=start or np.nanmin(values)<0 or np.nanmax(values)>100:
            raise ValueError(f"Metadados probabilísticos divergentes: {unit}, {first}")
        return {"inicio":start,"passo":end,"hora":int(cycle.timestamp())+end*3600,
                "v":np.where(np.isfinite(values),np.round(values,2),None).ravel().tolist()}

    series=[frame(item) for item in sorted(selected)]
    if not series:
        raise ValueError("tpg1 não encontrado nesta rodada.")
    tmp=out/"probabilidade.tmp"
    tmp.write_text(json.dumps(series,separators=(",",":"),allow_nan=False),encoding="utf-8")
    tmp.replace(out/"probabilidade.json")
    print("Probabilidade de chuva:",len(series),"janelas",flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rodada", help="YYYYMMDDHH UTC")
    parser.add_argument("cache", type=Path)
    parser.add_argument("--fonte", default=DEFAULT)
    parser.add_argument("--ate", default=168, type=int)
    parser.add_argument("--probabilidade",action="store_true")
    parser.add_argument("--conexoes",type=int,default=1,choices=range(1,5))
    args = parser.parse_args()
    cycle = datetime.strptime(args.rodada, "%Y%m%d%H").replace(tzinfo=timezone.utc)
    out = args.cache / args.rodada
    out.mkdir(parents=True, exist_ok=True)
    if args.probabilidade:
        probabilities(cycle,args.fonte,out)
        return
    steps = [*range(0, min(args.ate,144)+1,3), *range(150,args.ate+1,6)]
    with ThreadPoolExecutor(max_workers=args.conexoes) as pool:
        errors = []
        for step, task in [(s,pool.submit(prepare,cycle,args.fonte,s,out)) for s in steps]:
            try:
                task.result()
            except (ValueError, RuntimeError) as error:
                errors.append(str(error))
                print(f"+{step} h: {error}", flush=True)
    if errors:
        raise SystemExit(f"{len(errors)} passos incompletos")


if __name__ == "__main__":
    main()
