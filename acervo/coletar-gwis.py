"""Baixa GeoTIFFs numéricos do GWIS para a grade de entrega do portal."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
import math
import os
from pathlib import Path
import subprocess
from urllib.parse import urlencode
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image

URL="https://maps.effis.emergency.copernicus.eu/gwis"
STEP=360/5120
START=date(2026,8,1)
X,Y=math.floor((180-57.4)/STEP),math.floor((90-.4)/STEP)
W,H=math.ceil((180-51.6)/STEP)-X,math.ceil((90+5.4)/STEP)-Y
WEST,NORTH=-180+X*STEP,90-Y*STEP
BBOX=(WEST,NORTH-H*STEP,WEST+W*STEP,NORTH)


def curl(url, output):
    exe=str(Path(os.environ["SystemRoot"])/"System32"/"curl.exe") if os.name=="nt" else "curl"
    subprocess.run([exe,"-fsSL","--max-time","30","--retry","2",url,"-o",str(output)], check=True)


def params(name, day):
    return {"SERVICE":"WMS","VERSION":"1.1.1","REQUEST":"GetMap","LAYERS":"ecmwf."+name,
            "STYLES":"","FORMAT":"image/tiff","SRS":"EPSG:4326","BBOX":",".join(map(str,BBOX)),
            "WIDTH":W,"HEIGHT":H,"TIME":day.isoformat(),"TRANSPARENT":"TRUE"}


def read(path):
    with Image.open(path) as img:
        if img.mode!="F" or img.size!=(W,H):
            raise ValueError("Resposta GWIS não é GeoTIFF unibanda Float32 na grade solicitada.")
        scale=img.tag_v2.get(33550)
        tie=img.tag_v2.get(33922)
        if not scale or not tie or not np.allclose([scale[0],scale[1],tie[3],tie[4]],[STEP,STEP,WEST,NORTH],atol=1e-8,rtol=0):
            raise ValueError("Georreferenciamento GWIS inesperado.")
        array=np.asarray(img).copy()
        nodata=img.tag_v2.get(42113)
    array[(array<0)|~np.isfinite(array)]=np.nan
    if nodata is not None:
        array[array==float(nodata)]=np.nan
    if not np.any(np.isfinite(array)&(array>0)):
        raise ValueError("Grade sem sinal numérico válido no recorte; quadro omitido.")
    return array


def collect(folder, first, today):
    cap=folder/"capacidades.xml"
    curl(URL+"?SERVICE=WMS&REQUEST=GetCapabilities",cap)
    root=ET.parse(cap).getroot()
    dimensions={}
    for layer in root.findall(".//{*}Layer"):
        name=layer.findtext("{*}Name")
        dim=layer.find("{*}Dimension")
        if name in ("ecmwf.fwi","ecmwf.isi","ecmwf.dc") and dim is not None:
            dimensions[name]=date.fromisoformat(dim.attrib["default"][:10])
    if len(dimensions)!=3:
        raise ValueError("Validade padrão não informada para os três índices.")
    last=min(max(dimensions.values())+timedelta(days=1),today+timedelta(days=10))
    days=[first+timedelta(days=i) for i in range((last-first).days+1)]
    old_manifest=folder/"manifesto.json"
    anterior=date.fromisoformat(json.loads(old_manifest.read_text(encoding="utf-8"))["referencia"]) if old_manifest.exists() else today

    def fetch(item):
        d,name=item
        p=folder/f"{d}-{name}.tif"
        url=URL+"?"+urlencode(params(name,d))
        try:
            if p.exists() and d<min(today,anterior):
                read(p)
            else:
                tmp=p.with_suffix(".tmp")
                curl(url,tmp)
                read(tmp)
                tmp.replace(p)
            return name,d.isoformat(),url
        except (ValueError,OSError,subprocess.CalledProcessError) as error:
            print(f"{d} {name}: {error}",flush=True)
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        data=[v for v in pool.map(fetch,[(d,n) for d in days for n in ("fwi","isi","dc")]) if v]
    out={"referencia":today.isoformat(),"padrao":{n:d.isoformat() for n,d in dimensions.items()},
         "grade":{"oeste":WEST+STEP/2,"norte":NORTH-STEP/2,"passo":STEP,"largura":W,"altura":H},"fontes":data}
    tmp=folder/"manifesto.tmp"
    tmp.write_text(json.dumps(out,separators=(",",":")),encoding="utf-8")
    tmp.replace(old_manifest)
    print("Respostas verificadas:",len(data),"de",len(days)*3,flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("cache",type=Path)
    p.add_argument("--inicio",type=date.fromisoformat,default=START)
    p.add_argument("--referencia",type=date.fromisoformat,required=True)
    args=p.parse_args()
    args.cache.mkdir(parents=True,exist_ok=True)
    collect(args.cache,args.inicio,args.referencia)
