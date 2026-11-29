import argparse
import base64
import csv
from datetime import date, datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
import io
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import numpy as np
from osgeo import gdal, ogr, osr

ROOT = Path(__file__).resolve().parent
BASE = "https://dataserver-coids.inpe.br/queimadas/queimadas/"
RECORTE = ROOT / "dados/recorte.geojson"
LOCAL = ZoneInfo("America/Belem")
UTC = timezone.utc
NOW = datetime.now(UTC)
HOJE = NOW.astimezone(LOCAL).date()
HORA = int(NOW.timestamp()) // 3600 * 3600
CLASSES = ["Demais áreas", "UC federal", "Terra indígena", "UC e TI"]
CORES = [(34, 113, 73), (133, 174, 77), (238, 195, 56), (215, 99, 33), (124, 39, 37)]
gdal.UseExceptions()

def abrir(url):
    if os.environ.get("SANTAREM_CURL") == "1":
        resultado = subprocess.run([str(Path(os.environ["SystemRoot"])/"System32/curl.exe"), "-fLsS", "--max-time", "35", url], capture_output=True)
        if resultado.returncode:
            raise OSError("Falha HTTP ao consultar "+url.split("?")[0]+": "+resultado.stderr.decode("utf-8", "replace").strip())
        return resultado.stdout
    with urlopen(Request(url, headers={"User-Agent": "SituacaoSantarem/1.0"}), timeout=35) as resp:
        return resp.read()

def feicoes(caminho):
    with caminho.open(encoding="utf-8") as f:
        return json.load(f)["features"]

def geometria(feature):
    return ogr.CreateGeometryFromJson(json.dumps(feature["geometry"]))

zonas = {f["properties"]["tipo"]: geometria(f) for f in feicoes(RECORTE)}
area = zonas["recorte"]
oeste, leste, sul, norte = area.GetEnvelope()
municipios = [(geometria(f), f["properties"]["NM_MUN"]) for f in feicoes(ROOT / "dados/municipios.geojson")]
municipios = [(g.GetEnvelope(), g, n) for g, n in municipios]

def localizacao(lon, lat):
    if not oeste <= lon <= leste or not sul <= lat <= norte:
        return None
    p = ogr.Geometry(ogr.wkbPoint)
    p.AddPoint_2D(lon, lat)
    return p if area.Intersects(p) else None

def classificar(p, lon, lat):
    mun = next((n for (x0, x1, y0, y1), g, n in municipios if x0 <= lon <= x1 and y0 <= lat <= y1 and g.Intersects(p)), "")
    classe = next((i for i in (3, 1, 2) if zonas[f"zona{i}"].Intersects(p)), 0)
    return mun, classe

def linhas(dados):
    leitor = csv.DictReader(io.StringIO(dados.decode("utf-8-sig")))
    if not leitor.fieldnames or not {"lat", "lon", "satelite"}.issubset(leitor.fieldnames) or not {"data", "data_hora_gmt"}.intersection(leitor.fieldnames):
        raise ValueError("Cabeçalho do CSV de focos incompatível")
    for r in leitor:
        try:
            lat, lon = float(r["lat"]), float(r["lon"])
            hora = datetime.fromisoformat((r.get("data_hora_gmt") or r["data"]).strip()).replace(tzinfo=UTC)
            sat = r["satelite"].strip()
        except (KeyError, AttributeError, ValueError):
            continue
        p = localizacao(lon, lat)
        if p is None:
            continue
        yield (int(hora.timestamp()), round(lat, 5), round(lon, 5), sat), p, r

def focos(antigo, catalogo):
    inicio = (NOW - timedelta(hours=72)).astimezone(LOCAL).date()
    dias = {HOJE + timedelta(days=i) for i in range(-4, 2)}
    conhecidos = {date.fromisoformat(k) for k in antigo}
    dias_base = catalogo_dates(catalogo)
    semente = max(dias_base)+timedelta(days=1) if dias_base else HOJE
    dias |= {d for d in (semente+timedelta(days=i) for i in range((HOJE-semente).days+1)) if d not in conhecidos}
    dias = sorted(dias)
    def diario(d):
        nome = d.strftime("focos_diario_br_%Y%m%d.csv")
        return abrir(BASE+"focos/csv/diario/Brasil/"+nome)
    dir10 = BASE+"focos/csv/10min/"
    amostras = sorted(set(re.findall(r'href="(focos_10min_\d{8}_\d{4}\.csv)"', abrir(dir10).decode())), reverse=True)[:12]
    if not amostras:
        raise ValueError("Índice de lotes de 10 minutos vazio")
    recentes, por_dia, fontes = {}, {}, set()
    chaves = set()
    lotes_validos=[]
    with ThreadPoolExecutor(max_workers=5) as pool:
        tarefas = [(d, pool.submit(diario,d)) for d in dias if d <= NOW.date()]
        tarefas += [(n,pool.submit(abrir,dir10+n)) for n in reversed(amostras)]
        for d, f in tarefas:
            try:
                for k,p,r in linhas(f.result()):
                    if k in chaves:
                        continue
                    chaves.add(k)
                    t = datetime.fromtimestamp(k[0], UTC)
                    if t > NOW + timedelta(minutes=5):
                        continue
                    dia = t.astimezone(LOCAL).date().isoformat()
                    por_dia[dia] = por_dia.get(dia,0)+1
                    if t >= NOW - timedelta(hours=73):
                        mun, classe = classificar(p,k[2],k[1])
                        recentes[k] = [*k, mun, classe, numero(r.get("frp"))]
                if isinstance(d, date):
                    fontes.add(d)
                else:
                    lotes_validos.append(d)
            except (OSError, ValueError) as erro:
                logging.warning("%s: %s", d or "lote de 10 min", erro)
    if not fontes or not lotes_validos:
        raise ValueError("Cobertura do feed não pôde ser validada")
    cobertura = datetime.strptime(max(lotes_validos), "focos_10min_%Y%m%d_%H%M.csv").replace(tzinfo=UTC)
    serie = dict(antigo)
    for i in range((HOJE-inicio).days+1):
        d = inicio+timedelta(days=i)
        exigidos = {d,d+timedelta(days=1)} if d+timedelta(days=1)<=NOW.date() else {d}
        if exigidos <= fontes:
            serie[d.isoformat()] = por_dia.get(d.isoformat(),0)
    for d in fontes:
        for local in (d,d-timedelta(days=1)):
            if local < HOJE and {local,local+timedelta(days=1)} <= fontes:
                serie[local.isoformat()] = por_dia.get(local.isoformat(),0)
    return {"atualizado":NOW.isoformat(),"lote":cobertura.isoformat(),
        "dias_utc":[d.isoformat() for d in sorted(fontes)],
        "pontos":sorted(recentes.values(),reverse=True),"serie":serie}

def catalogo_dates(catalogo):
    return {date.fromisoformat(d) for d in catalogo}

def numero(v):
    try:
        x=float(v)
        return x if np.isfinite(x) else None
    except (ValueError, TypeError):
        return None

def acumular(v):
    return round(sum(v),1) if v and all(x is not None for x in v) else None

def meteorologia():
    variaveis = ["precipitation","relative_humidity_2m","temperature_2m","wind_speed_10m","wind_direction_10m","wind_gusts_10m"]
    grade = [(round(float(y),2), round(float(x),2)) for y in np.arange(-5.0,.51,.5) for x in np.arange(-57.5,-51.99,.5) if localizacao(x,y)]
    blocos = []
    destino = os.environ.get("METEO_URL","https://api.open-meteo.com/v1/forecast")
    for i in range(0,len(grade),14):
        grupo = grade[i:i+14]
        query = {"latitude":",".join(str(y) for y,x in grupo),"longitude":",".join(str(x) for y,x in grupo),
            "hourly":",".join(variaveis),"past_days":7,"forecast_days":4,"timeformat":"unixtime","timezone":"GMT"}
        if os.environ.get("METEO_API_KEY"):
            query["apikey"] = os.environ["METEO_API_KEY"]
        itens = json.loads(abrir(destino+"?"+urlencode(query)))
        if not isinstance(itens,list):
            itens=[itens]
        if len(itens)!=len(grupo):
            raise ValueError("Grade meteorológica incompleta")
        blocos.extend(zip(grupo,itens))
    saida=[]
    for (y,x),item in blocos:
        h=item["hourly"]; t=h["time"]; j=t.index(HORA)
        ch=h["precipitation"]
        acumulados=[acumular(ch[j-n+1:j+1]) if j+1>=n else None for n in (24,168)]
        valores=[[h[k][i] for k in variaveis]+[acumular(ch[i+1:i+25]) if i+24<len(ch) else None] for i in range(j,j+72)]
        saida.append([y,x,*acumulados,valores])
    return {"atualizado":NOW.isoformat(),"inicio":HORA,"pontos":saida}

def processar_raster(url, diretorio, id_, NDWR=False):
    ext = ".nc" if url.endswith(".nc") else ".tif"
    src = diretorio / (id_+ext)
    src.write_bytes(abrir(url))
    ds=gdal.Open(str(src))
    metadado=re.search(r"since (\d{4})-(\d{1,2})-(\d{1,2})[ T]([0-9:]+)",ds.GetMetadata().get("time#units",""))
    arquivo_data=re.search(r"_(\d{8})\.nc$",url)
    if arquivo_data:
        validade=datetime.strptime(arquivo_data.group(1),"%Y%m%d").date().isoformat()
        horario=""
    elif metadado:
        y,m,d,h=metadado.groups()
        validade=date(int(y),int(m),int(d)).isoformat()
        horario=h
    else:
        raise ValueError("Validade do produto sem metadado temporal")
    grade=gdal.Warp("",ds,format="MEM",srcSRS="EPSG:4326",dstSRS="EPSG:3857",width=600,height=600,
        cutlineDSName=str(RECORTE),cutlineWhere="tipo = 'recorte'",cropToCutline=True,
        dstNodata=-999,resampleAlg="near")
    a=grade.ReadAsArray()
    valid=np.isfinite(a)&(a>=0)&(a<= (366 if NDWR else 1))
    if not valid.any():
        raise ValueError("Sem valores válidos no recorte")
    gt=grade.GetGeoTransform()
    origem=osr.SpatialReference(); origem.ImportFromEPSG(3857)
    wgs=osr.SpatialReference(); wgs.ImportFromEPSG(4326); wgs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    tf=osr.CoordinateTransformation(origem,wgs)
    esquerda, topo, _=tf.TransformPoint(gt[0],gt[3])
    direita, fundo, _=tf.TransformPoint(gt[0]+600*gt[1],gt[3]+600*gt[5])
    res={"data":validade,"hora":horario,"limites":[[fundo,esquerda],[topo,direita]]}
    if NDWR:
        # Uma grade de consulta com aproximadamente 5 km por célula.
        amostra=a[2::5,2::5]
        res["grade"]=np.where((amostra>=0)&(amostra<=366), amostra, -1).astype(np.int16).tolist()
        return res
    png=gdal.GetDriverByName("MEM").Create("",600,600,4,gdal.GDT_Byte)
    classes=np.digitize(a,[.15,.4,.7,.95],right=True)
    rgb=np.array(CORES)[classes]
    for i in range(3):
        png.GetRasterBand(i+1).WriteArray(np.where(valid,rgb[:,:,i],0).astype(np.uint8))
    png.GetRasterBand(4).SetColorInterpretation(gdal.GCI_AlphaBand)
    png.GetRasterBand(4).WriteArray((valid*255).astype(np.uint8))
    arquivo=diretorio/(id_+".png")
    gdal.GetDriverByName("PNG").CreateCopy(str(arquivo),png)
    res["imagem"]="data:image/png;base64,"+base64.b64encode(arquivo.read_bytes()).decode()
    return res

def risco(anterior):
    pasta=BASE+"riscofogo_meteorologia/"
    destinos={}
    for nome,sub,padrao in [("observado","observado/risco_fogo/",r'INPE_FireRiskModel_2\.2_FireRisk_\d{8}\.nc'),
                            ("dias_sem_chuva","observado/numero_dias_sem_chuva/",r'INPE_FireRiskModel_2\.2_NDWR_\d{8}\.nc')]:
        raiz=pasta+sub
        arquivos=re.findall(r'href="('+padrao+r')"',abrir(raiz+"?C=M;O=D").decode())
        if arquivos:
            destinos[nome]=raiz+max(arquivos)
    destinos.update({f"t{i}":pasta+f"previsto/risco_fogo/RF.PREV.T{i}.tif" for i in range(4)})
    saida={}
    with tempfile.TemporaryDirectory() as tmp:
        for nome,url in destinos.items():
            try:
                ja=anterior.get(nome,{})
                if nome.startswith("t") or ja.get("fonte")!=url:
                    saida[nome]=processar_raster(url,Path(tmp),nome,nome=="dias_sem_chuva")
                    saida[nome]["fonte"]=url
                else:
                    saida[nome]=ja
            except (OSError, RuntimeError, ValueError) as erro:
                logging.warning("Risco %s: %s",nome,erro)
                if nome in anterior:
                    saida[nome]=anterior[nome]
    if not saida:
        raise ValueError("Nenhum produto de risco pôde ser lido")
    return saida

def principal():
    p=argparse.ArgumentParser()
    p.add_argument("--saida",type=Path,required=True)
    p.add_argument("--anterior",type=Path)
    p.add_argument("--historico",type=Path)
    argumentos=p.parse_args()
    base=json.loads(argumentos.anterior.read_text("utf-8")) if argumentos.anterior and argumentos.anterior.exists() else {}
    acervo=json.loads((ROOT/"public/historico-focos.json").read_text("utf-8"))
    estado=dict(base)
    if argumentos.historico:
        cont={}
        vistos=set()
        for arquivo in sorted(argumentos.historico.glob("focos_mensal_br_2026*.csv")):
            if arquivo.stem[-2:] not in ("08","09","10","11"):
                continue
            for k,_,_ in linhas(arquivo.read_bytes()):
                if k in vistos:
                    continue
                vistos.add(k)
                dia=datetime.fromtimestamp(k[0],UTC).astimezone(LOCAL).date().isoformat()
                if "2026-08-01"<=dia<="2026-11-26":
                    cont[dia]=cont.get(dia,0)+1
        if len(cont)<100:
            raise ValueError("Acervo de focos insuficiente")
        acervo={ (date(2026,8,1)+timedelta(days=i)).isoformat():cont.get((date(2026,8,1)+timedelta(days=i)).isoformat(),0) for i in range(118)}
        (ROOT/"public/historico-focos.json").write_text(json.dumps(acervo,separators=(",",":")),"utf-8")
    consultas={"focos":lambda:focos(base.get("focos",{}).get("serie",{}),acervo)}
    def horas_desde(dt):
        return (NOW-datetime.fromisoformat(dt)).total_seconds()/3600 if dt else float("inf")
    if horas_desde(base.get("tempo",{}).get("atualizado")) >= 1:
        consultas["tempo"]=meteorologia
    if horas_desde(base.get("risco_atualizado")) >= 2:
        consultas["risco"]=lambda:risco(base.get("risco",{}))
    with ThreadPoolExecutor(max_workers=3) as pool:
        resultados={k:pool.submit(fn) for k,fn in consultas.items()}
        for k,f in resultados.items():
            try:
                estado[k]=f.result()
                if k=="risco":
                    estado["risco_atualizado"]=NOW.isoformat()
            except (OSError, ValueError, KeyError, RuntimeError) as erro:
                logging.warning("%s indisponível: %s",k,erro)
    if not estado.get("focos") and not estado.get("tempo") and not estado.get("risco"):
        raise SystemExit("Nenhuma fonte disponível e nenhuma versão anterior.")
    estado["coleta"]=NOW.isoformat()
    dt=argumentos.saida.with_suffix(".tmp")
    dt.write_text(json.dumps(estado,ensure_ascii=False,separators=(",",":"),allow_nan=False),"utf-8")
    dt.replace(argumentos.saida)
    print({k:len(v) if isinstance(v,dict) else v for k,v in estado.items()})

if __name__=="__main__":
    logging.basicConfig(level=logging.WARNING)
    principal()
