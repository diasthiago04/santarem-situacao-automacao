"""Recorta produtos diários oficiais do Programa Queimadas/INPE."""
import argparse
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess

import numpy as np
from osgeo import gdal

ROOT = "https://dataserver-coids.inpe.br/queimadas/queimadas/riscofogo_meteorologia"
GRID = {"oeste": -57.425, "norte": .425, "passo": .05, "largura":118, "altura":118}
BOUNDS = (-57.45, -5.45, -51.55, .45)


def download(url, path=None):
    curl = str(Path(os.environ["SystemRoot"]) / "System32" / "curl.exe") if os.name == "nt" else "curl"
    args = [curl, "-fLsS", "--retry", "2", "--max-time", "65", url]
    if path:
        if path.is_file() and ".PREV." not in path.name:
            return
        temp = path.with_suffix(path.suffix + ".tmp")
        subprocess.run([*args, "-o", str(temp)], check=True)
        temp.replace(path)
    else:
        return subprocess.check_output(args).decode("utf-8")


def listing(folder, pattern):
    url = ROOT+"/"+folder+"/"
    return [url+n for n in sorted(set(re.findall('href="('+pattern+r')"',download(url))))]


def day_of(url):
    return datetime.strptime(re.search(r"(\d{8})\.[^.]+$",url)[1],"%Y%m%d").date()


def read(url, cache, mask):
    path = cache / url.rsplit("/",1)[-1]
    download(url,path)
    ds = gdal.Open(str(path))
    meta = ds.GetMetadata()
    gt = ds.GetGeoTransform()
    frame = gdal.Warp("",ds,format="MEM",outputBounds=BOUNDS,width=118,height=118,
                      srcSRS="EPSG:4326",dstSRS="EPSG:4326",cutlineDSName=str(mask),
                      dstNodata=-999,resampleAlg="near")
    v = np.array(frame.ReadAsArray(),dtype=float)
    v[v == -999] = np.nan
    return v, {**meta, **ds.GetRasterBand(1).GetMetadata()}, [abs(gt[1]),abs(gt[5])]


def record(v, name, unit, valid, sources, original, digits=2):
    if not np.isfinite(v).any():
        raise ValueError(f"Sem valores válidos em {name}")
    return {"nome":name,"unidade":unit,"validade":valid,"fontes":sources,"resolucaoOrigem":original,
            "valores":np.where(np.isfinite(v),np.round(v,digits),None).ravel().tolist()}


def collect(cache, mask):
    result = {}
    def save(key, url, name, unit, lo, hi, valid=None, digits=2):
        v, meta, origin = read(url,cache,mask)
        date_text = valid or day_of(url).isoformat()
        result[key] = record(np.where((v>=lo)&(v<=hi),v,np.nan),name,unit,date_text,[url],origin,digits)
    observed = listing("observado/risco_fogo",r"INPE_FireRiskModel_2\.2_FireRisk_\d{8}\.nc")[-1]
    save("observado",observed,"Risco de Fogo observado","",0,1,digits=5)
    dry = listing("observado/numero_dias_sem_chuva",r"INPE_FireRiskModel_2\.2_NDWR_\d{8}\.nc")[-1]
    save("secos",dry,"Dias sem chuva","dias",0,120,digits=0)
    aod = listing("observado/fumaca_aod469",r"media_diaria_aod469_\d{8}\.tiff")[-1]
    save("aod",aod,"Profundidade óptica de aerossóis · 469 nm","",0,20,digits=3)
    rain = listing("observado/precipitacao",r"INPE_FireRiskModel_2\.2_Precipitation_\d{8}\.nc")[-7:]
    when = [day_of(url) for url in rain]
    consecutive = len(when)==7 and (when[-1]-when[0]).days==6
    total=None
    for i,url in enumerate(rain):
        if not consecutive and i!=len(rain)-1:
            continue
        v,meta,origin=read(url,cache,mask)
        if meta.get("prec#units") != "mm/day":
            raise ValueError("Unidade diária de precipitação INPE inesperada.")
        v=np.where(v>=0,v,np.nan)
        total=v.copy() if total is None else total+v
    result["chuvaDia"]=record(v,"Precipitação estimada · dia","mm",when[-1].isoformat(),[rain[-1]],origin)
    if consecutive:
        result["chuva7"]=record(total,"Precipitação estimada · 7 dias","mm",f"{when[0]} a {when[-1]}",rain,origin)

    for folder,prefix,label,unit,lo,hi in (
        ("risco_fogo","RF","Risco de Fogo previsto","",0,1),
        ("precipitacao","PREC","Precipitação prevista","mm",0,1000),
        ("temperatura","TEMP","Temperatura prevista","°C",-30,65),
        ("umidade_relativa","UR","Umidade relativa prevista","%",0,100),
    ):
        for i in range(4):
            url=f"{ROOT}/previsto/{folder}/{prefix}.PREV.T{i}.tif"
            try:
                v,meta,origin=read(url,cache,mask)
                pattern=re.search(r"since (\d{4})-(\d{1,2})-(\d{1,2})[ T](\d{2}):(\d{2}):(\d{2})",meta.get("time#units",""))
                if not pattern:
                    raise ValueError("Validade ausente.")
                origin_time=datetime(*map(int,pattern.groups()),tzinfo=timezone.utc)
                offset=float(meta["NETCDF_DIM_time"])
                stamp=(origin_time+timedelta(hours=offset)).isoformat()
                if prefix=="TEMP":
                    if meta.get("units")!="K":
                        raise ValueError("Unidade inesperada para a temperatura prevista.")
                    v=v-273.15
                if prefix=="PREC" and meta.get("units")!="kg m**-2":
                    raise ValueError("Unidade inesperada para a precipitação prevista.")
                if prefix=="UR" and meta.get("units")!="%":
                    raise ValueError("Unidade inesperada para a umidade prevista.")
                result[prefix+str(i)]=record(np.where((v>=lo)&(v<=hi),v,np.nan),label,unit,stamp,[url],origin,5 if prefix=="RF" else 2)
            except (RuntimeError,ValueError,subprocess.CalledProcessError) as error:
                print(f"{prefix} T{i}: {error}",flush=True)
    return {"grade":GRID,"atualizado":datetime.now(timezone.utc).isoformat(),"produtos":result}


def main():
    gdal.UseExceptions()
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("cache",type=Path)
    p.add_argument("recorte",type=Path)
    p.add_argument("saida",type=Path)
    args=p.parse_args()
    args.cache.mkdir(parents=True,exist_ok=True)
    args.saida.parent.mkdir(parents=True,exist_ok=True)
    result=collect(args.cache,args.recorte)
    tmp=args.saida.with_suffix(".tmp")
    tmp.write_text(json.dumps(result,ensure_ascii=False,separators=(",",":"),allow_nan=False),encoding="utf-8")
    tmp.replace(args.saida)
    print({k:x["validade"] for k,x in result["produtos"].items()})


if __name__=="__main__":
    main()
