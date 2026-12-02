"""Empacota boletins HTML autossuficientes para o painel e o Drive."""
import argparse
import base64
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from html import escape
import json
import os
from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "boletins-piloto"))
os.environ.setdefault("MPLCONFIGDIR", str(Path(os.environ.get("PAINEL_DADOS", ROOT / ".local")) / "matplotlib"))

import numpy as np
from shapely import intersects_xy, union_all
from shapely.geometry import GeometryCollection, Point, shape
from shapely.strtree import STRtree

from calcular import ASSETS, LOCAL, PROJECT, TZ, decode_polygons, grid, projected, read, risk, sectors, stamp, weather
from mapear_expansao import background, bordas, map_event, parts, prior_archive, root_of

@lru_cache
def map_base():
    return background()

def focus_source(day, start, end):
    path = ASSETS / "focos" / f"{day}.json"
    if path.is_file():
        return {tuple(r[:4]) for r in read(path) if start <= r[0] < end}, "acervo diário INPE do painel"
    import csv
    points = set()
    limits = []
    utc = timezone.utc
    for day_utc in {datetime.fromtimestamp(t, utc).date() for t in (start, end-1)}:
        path = LOCAL / "diarios-etapa2" / f"focos_diario_br_{day_utc:%Y%m%d}.csv"
        with path.open(encoding="utf-8-sig", newline="") as source:
            timestamps = []
            for r in csv.DictReader(source):
                ts = datetime.fromisoformat(r["data_hora_gmt"].strip()).replace(tzinfo=utc).timestamp()
                timestamps.append(ts)
                y, x = float(r["lat"]), float(r["lon"])
                if start <= ts < end and -5.4 <= y <= .6 and -57.8 <= x <= -51.6:
                    points.add((ts, y, x, r["satelite"].strip()))
            if not timestamps or datetime.fromtimestamp(min(timestamps),utc).date() != day_utc or datetime.fromtimestamp(max(timestamps),utc).date() != day_utc:
                raise ValueError(f"CSV de focos inválido para {day_utc}.")
            limits.append(max(timestamps))
    return points, f"arquivos diários INPE, último registro nacional disponível em {stamp(max(limits))}. Sujeito a atualizações da fonte"

def generate(day, hours, archive, sector_file, output):
    day_start = int(datetime.combine(day, time(), TZ).timestamp())
    start, end = (day_start + h*3600 for h in hours)
    front_start, front_end = (day_start + h*3600 for h in ((6,18) if hours == (0,24) else hours))
    is_daily = hours == (0,24)
    suffix = "diario" if is_daily else f"6h-{hours[1]:02d}00"
    name = f"{day}-{suffix}"
    end_label = f"{hours[1]:02d}h"
    window = f"{hours[0]:02d}h–{end_label}"
    front_window = "06h–18h" if is_daily else window
    filename = output / f"{name}.zip"
    if filename.exists():
        return filename
    ll_aoi = shape(read(LOCAL/"territorial-fontes/recorte.geojson")["features"][0]["geometry"])
    aoi, zone_features, roads = map_base()
    named = defaultdict(list)
    for kind, label, geom in zone_features:
        if geom.intersects(aoi):
            named[kind,label].append(geom.intersection(aoi))
    named = {k:union_all(v) for k,v in named.items()}
    uc, ti = (union_all([g for (k,_),g in named.items() if k == kind]) for kind in ("uc","ti"))
    protected = uc.union(ti)
    territorial = {"UC federal":uc.difference(ti), "Terra indígena":ti.difference(uc),
                   "UC e TI":uc.intersection(ti), "Demais áreas":aoi.difference(protected)}
    sector_ll = {k:g.intersection(ll_aoi) for k,g in sectors(sector_file).items()}
    sector = {k:projected(g).intersection(aoi) for k,g in sector_ll.items()}
    rows, source = focus_source(day, start, end)
    rows = sorted(rows)
    lon, lat = np.array([r[2] for r in rows]), np.array([r[1] for r in rows])
    keep = intersects_xy(ll_aoi,lon,lat)
    x, y = PROJECT(lon[keep],lat[keep])
    frame = read(archive / "evolucao" / f"{day}.json")
    previous, lineage = prior_archive(day.isoformat(),set(r[4] for r in read(archive/"ativos"/f"{day}.json")["focos"] if front_start<=r[0]<front_end),archive)
    daily_parts = defaultdict(list)
    for rec in frame["eventos"]:
        daily_parts[root_of(lineage,rec["id"])].extend(rec["p"])
    recent, before, detections, interval = (defaultdict(list) for _ in range(4))
    for ts, y0, x0, _, eid in read(archive/"ativos"/f"{day}.json")["focos"]:
        eid = root_of(lineage,eid)
        if end-72*3600 <= ts < end:
            detections[eid].append(ts)
        if day_start <= ts < front_end:
            point = Point(*PROJECT(x0,y0))
            if ts >= front_start:
                recent[eid].append(point)
            else:
                before[eid].append(point)
            if start <= ts < end:
                interval[eid].append(point)
    def footprint(points):
        return union_all([p.buffer(400,quad_segs=12) for p in points])
    geometries = ({k:decode_polygons(v) for k,v in daily_parts.items()} if is_daily else
                  {k:footprint(v).intersection(aoi) for k,v in interval.items()})
    if is_daily:
        area = decode_polygons(read(archive/"perimetros"/f"{day}.json"))
    else:
        area = union_all([p for geometry in geometries.values() for p in parts(geometry,"Polygon")])
    shapes = list(geometries.values())
    tree = STRtree(shapes)
    inpe = read(ASSETS/"meteorologia/inpe.json")
    observed = inpe["produtos"]["observado"]
    observed_valid = is_daily and observed["validade"] == day.isoformat()
    def summarize(geom, mask=None, ll=None):
        geom = union_all(list(parts(geom,"Polygon")))
        if geom.is_empty: return [0 if mask is None else int(mask.sum()),0,0.0,None]
        if mask is None: mask = intersects_xy(geom,x,y)
        count = sum(shapes[i].intersection(geom).area > 0 for i in tree.query(geom,predicate="intersects"))
        return [int(mask.sum()),int(count),area.intersection(geom,grid_size=.01).area/10000,
                risk(observed["valores"], grid(inpe["grade"],ll)) if observed_valid and ll is not None else None]
    hits_uc, hits_ti = intersects_xy(uc,x,y), intersects_xy(ti,x,y)
    groups = [hits_uc & ~hits_ti,hits_ti & ~hits_uc,hits_uc & hits_ti,~(hits_uc|hits_ti)]
    total = summarize(aoi,np.ones(len(x),dtype=bool),ll_aoi)
    classes = {k:summarize(g,m) for (k,g),m in zip(territorial.items(),groups)}
    if sum(row[0] for row in classes.values()) != total[0] or abs(sum(row[2] for row in classes.values())-total[2]) > .1:
        raise ValueError("A soma territorial diverge do recorte.")
    outside = aoi.difference(union_all(list(sector.values())))
    sector_rows = {k:summarize(g,ll=sector_ll[k]) for k,g in sector.items()}
    sector_rows["Fora dos setores"] = summarize(outside)
    protected_rows = {k:summarize(g.intersection(protected)) for k,g in sector.items()}
    names = [(label,kind,summarize(g)) for (kind,label),g in named.items() if not g.is_empty]
    names = sorted((r for r in names if r[2][0] or r[2][1]),key=lambda r:(-r[2][0],r[0]))
    ranked = []
    for eid, pts in recent.items():
        base = union_all([decode_polygons(previous[eid]),footprint(before[eid]).intersection(aoi)])
        plume = footprint(pts)
        lines, detached, added = bordas(base,plume,aoi)
        if not lines:
            continue
        lines.sort(key=lambda g:g.length,reverse=True)
        ts = detections[eid]
        ev = {"id":eid,"maior_borda_km":lines[0].length/1000,
              "days":len({datetime.fromtimestamp(t,TZ).date() for t in ts}),
              "last":max(ts),"hectares":geometries.get(eid,GeometryCollection()).area/10000,
              "points":len(pts),"lines":[g.length/1000 for g in lines]}
        ranked.append((ev,(base,plume,added,detached,lines,pts)))
    ranked.sort(key=lambda pair:(-pair[0]["maior_borda_km"],-pair[0]["days"],-pair[0]["hectares"],pair[0]["id"]))
    map_dir = output / name
    map_dir.mkdir(exist_ok=True)
    events = []
    for ev, geom in ranked[:8]:
        added, lines = geom[2], geom[4]
        ev["setores"] = [k for k,g in sector.items() if added.intersection(g).area > 0]
        ev["protected"] = [f"{k[1]} · {fmt(added.intersection(g).area/10000)} ha · {fmt(sum(l.intersection(g).length for l in lines)/1000,2)} km" for k,g in named.items() if added.intersection(g).area > 0]
        image = map_dir/f"evento-{ev['id']}.png"
        map_event(ev,geom,image,aoi,zone_features,roads,sector,day.isoformat(),front_window)
        ev["map"] = image_uri(image)
        events.append(ev)
    model = next((v for p in (LOCAL/"meteorologia/ifs.json",ASSETS/"meteorologia/ifs.json")
                  if p.is_file() and int((v:=read(p))["rodada"])<end and any(end<q["hora"]<=end+86400 for q in v["quadros"])),None)
    summary = dict(day=day,window=window,front_window=front_window,total=total,classes=classes,sectors=sector_rows,
                   protected=protected_rows,names=names,events=events,front_count=len(ranked),front_candidates=len(recent),
                   source=source,area_label="Influência nova (ha)" if is_daily else "Influência da janela (ha)",
                   event_label="Eventos" if is_daily else "Eventos com focos vinculados", observed=observed_valid,
                   weather=({k:weather(model,g,end) for k,g in {"Oeste do Pará":ll_aoi,**sector_ll}.items()} if model else {}),
                   model=stamp(model["rodada"]) if model else None)
    tmp = filename.with_suffix(".tmp")
    with ZipFile(tmp,"w",ZIP_DEFLATED) as package:
        package.writestr(f"{name}.html", render(summary))
    tmp.replace(filename)
    print(name,total[:3],len(events),flush=True)
    return filename

def fmt(v,dec=1):
    return "—" if v is None else f"{v:,.{dec}f}".translate(str.maketrans(",.",".,"))

def image_uri(path):
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()

HELP = {
    "Focos":"Detecções distintas do INPE dentro do período e da seleção.",
    "Eventos":"Identidades do acervo causal com polígono diário que intercepta a seleção.",
    "Eventos com focos vinculados":"Identidades do acervo causal com detecções entre o início inclusivo e o fim exclusivo da janela.",
    "Influência nova (ha)":"Área acrescentada à união acumulada dos polígonos de influência do fogo, em hectares.",
    "Influência da janela (ha)":"Área da união dos buffers de 400 m dos focos vinculados na janela, em hectares, após recorte.",
    "Maior borda (km)":"Comprimento do maior trecho contínuo da borda externa de expansão detectada do evento.",
    "Dias em 72 h":"Número de datas civis com detecções vinculadas nas 72 h anteriores ao corte.",
    "Influência (ha)":"Área da união de influência do evento no período.",
    "Validade":"Horário local da previsão. Para chuva, indica o fim do intervalo.",
    "Chuva (mm)":"Chuva média espacial prevista para o intervalo de três horas.",
    "Rajada (km/h)":"Maior rajada prevista entre as células válidas da seleção."
}

def table(cols, rows):
    labels = []
    for label in cols:
        info = HELP.get(label,f"{label} para a seleção indicada na primeira coluna.")
        labels.append(f'<th scope="col"><button class="hint" data-tip="{escape(info)}">{escape(label)}</button></th>')
    body = "".join("<tr><th scope='row'>"+r[0]+"</th>"+"".join(f"<td>{v}</td>" for v in r[1:])+"</tr>" for r in rows)
    return '<div class="scroll"><table><thead><tr>'+"".join(labels)+"</tr></thead><tbody>"+body+"</tbody></table></div>"

def render(d):
    day = d["day"].strftime("%d/%m/%Y")
    total = d["total"]
    cols = ["Focos",d["event_label"],d["area_label"]]
    risk_cols = ["Alto (%)","Crítico (%)","Cobertura (%)"] if d["observed"] else []
    def formatted(row, include_risk=False):
        cells = [fmt(row[0],0),fmt(row[1],0),fmt(row[2])]
        if include_risk and risk_cols:
            cells += [fmt((row[3] or {}).get(key)) for key in ("alto_pct","critico_pct","cobertura_pct")]
        return cells
    def territorial(label, rows, do_risk=False):
        return table([label,*cols,*(risk_cols if do_risk else [])],[[escape(k),*formatted(v,do_risk)] for k,v in rows.items()])
    def metric(v, label):
        return f"<div><strong>{v}</strong><span>{escape(label)}</span></div>"
    event_rows = []
    for e in d["events"]:
        event_rows.append([f"#{e['id']}",escape(", ".join(e["setores"]) or "Fora dos setores"),
                           fmt(e["days"],0),fmt(e["points"],0),stamp(e["last"])[11:16],
                           fmt(e["hectares"]),fmt(e["maior_borda_km"],2),fmt(len(e["lines"]),0),
                           "<br>".join(map(escape,e["protected"])) or "—",
                           f'<button class="map" data-event="{e["id"]}">Ver mapa</button>'])
    maps = json.dumps({e["id"]:[e["map"]," · ".join(f"{i}) {fmt(v,2)} km" for i,v in enumerate(e["lines"],1))]
                       for e in d["events"]})
    meteorology = []
    for k, rows in d["weather"].items():
        forecast_rows = [[escape(r["hora"][8:10]+"/"+r["hora"][5:7]+" "+r["hora"][11:16]),
                          *[fmt(r.get(key)) for key in ("chuva_mm","temperatura_c","umidade_pct","vento_kmh","vento_de_graus","rajada_max_kmh")]] for r in rows]
        meteorology.append(f"<details {'open' if k == 'Oeste do Pará' else ''}><summary>{escape(k)}</summary>"+
                           table(["Validade","Chuva (mm)","Temperatura (°C)","UR (%)","Vento (km/h)","Direção (°)","Rajada (km/h)"],forecast_rows)+"</details>")
    context = f'Rodada IFS de {escape(d["model"])}. Chuva por intervalo de 3 h. A direção indica de onde o vento sopra.' if d["model"] else 'Sem rodada IFS arquivada com validade posterior e disponível até o corte.'
    risk_text = ('Risco observado do INPE disponível para a data. Faixas Alto (>0,70 até 0,95) e Crítico (>0,95). A cobertura é a parcela com dados válidos.'
                 if d["observed"] else 'Sem grade de risco observado com validade correspondente a este período no acervo consultado.')
    protected_n = sum(d["classes"][k][0] for k in ("UC federal","Terra indígena","UC e TI"))
    main_sector = max(d["sectors"].items(),key=lambda x:x[1][0])
    primary = d["events"][0] if d["events"] else None
    front_summary = (f'O evento #{primary["id"]} teve o maior trecho medido, com {fmt(primary["maior_borda_km"],2)} km.'
                     if primary else 'Sem trechos de expansão conectada medidos na janela.')
    cards = "".join(metric(v,k) for k,v in zip(cols,formatted(total)))
    return f"""<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Boletim do fogo · Operação Pará Oeste · {day} · {d['window']}</title>
<style>
:root{{font:16px system-ui;color:#172d27;background:#edf2ee}}*{{box-sizing:border-box}}body{{margin:0}}main{{max-width:1200px;padding:1rem;margin:auto}}header,section{{background:#fff;border:1px solid #d4e3d8;border-radius:10px;padding:1.1rem 1.3rem;margin-bottom:1rem}}header{{border-top:6px solid #21634b}}h1{{font-size:clamp(1.5rem,4vw,2.25rem);margin:.35rem 0}}h2{{font-size:1.22rem;margin:0 0 .7rem}}p,li{{line-height:1.5}}.cards{{display:flex;align-items:center;justify-content:space-between;gap:1rem;flex-wrap:wrap}}.cards div{{background:#eaf3ed;padding:.65rem;border-radius:7px;flex:1;min-width:150px}}.cards strong{{display:block;font-size:1.35rem;color:#215b45}}.cards span,small{{color:#405d51}}.scroll{{overflow:auto}}table{{border-collapse:collapse;width:100%;font-size:.86rem}}th,td{{padding:.52rem;border-bottom:1px solid #dce8df;text-align:center;vertical-align:middle}}tr>:first-child{{text-align:left}}thead{{background:#eaf3ed}}tbody tr:nth-child(even){{background:#f8faf8}}button{{font:inherit;cursor:pointer}}.hint{{border:0;padding:0;background:none;color:inherit;font-weight:bold;text-decoration:none;cursor:help}}.map,dialog button{{border:1px solid #a5beaf;background:#eaf3ed;color:#215b45;border-radius:5px;padding:.32rem .5rem;white-space:nowrap}}dialog{{max-width:min(950px,96vw);max-height:92vh;border:1px solid #acc0b3;border-radius:10px;color:inherit}}dialog::backdrop{{background:#17382d99}}dialog img{{width:100%;max-height:67vh;object-fit:contain}}#tip{{max-width:min(22rem,93vw);padding:.7rem;background:#fff;border:1px solid #759a88;border-radius:8px;color:inherit;inset:auto;margin:0}}details{{margin-top:.8rem}}summary{{cursor:pointer;color:#215b45;font-weight:650}}
</style><body><main>
<header>
<h1>Boletim de situação do fogo · Operação Pará Oeste</h1><p><strong>{day} · {d['window']}</strong> · Horário de Santarém (UTC−3) · Reconstrução retrospectiva</p>
<div class="cards">{cards}</div></header>
<section><h2>Síntese</h2><ul><li>{escape(main_sector[0])} teve {fmt(main_sector[1][0],0)} focos, maior contagem entre as seleções da tabela de setores.</li>
<li>{fmt(protected_n,0)} focos foram detectados em UCs federais, terras indígenas ou na sobreposição entre elas.</li>
<li>Entre {d['front_window']}, foram medidos trechos em {fmt(d['front_count'],0)} dos {fmt(d['front_candidates'],0)} eventos com focos associados na janela. {front_summary}</li>
<li>{risk_text}</li></ul></section>
<section><h2>Setores e restante do recorte</h2>{territorial("Setor",d["sectors"],True)}
<h3>Dentro de áreas protegidas, por setor</h3>{territorial("Setor",d["protected"])}</section>
<section><h2>Áreas protegidas</h2>{territorial("Classe",d["classes"])}
<h3>UCs federais e terras indígenas com registros</h3>{table(["Área protegida","Tipo",*cols],[[escape(k),"UC federal" if kind=="uc" else "Terra indígena",*formatted(row)] for k,kind,row in d["names"]])}
<p><small>Contagens de focos e áreas são exclusivas nas classes territoriais. Na tabela por nome, sobreposições entre áreas protegidas podem repetir registros. A contagem de eventos por território indica interseção e não é aditiva.</small></p></section>
<section><h2>Eventos em destaque</h2><p>Bordas de expansão detectada entre {d['front_window']}. A ordem segue o maior trecho, com desempate por persistência e área de influência.</p>
{table(["Evento","Setor","Dias em 72 h","Focos vinculados na janela de frentes","Última detecção","Influência (ha)","Maior borda (km)","Trechos","Áreas protegidas interceptadas","Mapa"],event_rows) if event_rows else "<p>Sem mapas para o período.</p>"}
<p><small>A borda é medida na expansão externa conectada à influência anterior, usando buffers de 400 m. Exclui manchas desconectadas, buracos, costuras e bordas do recorte. As medidas representam a geometria de influência das detecções. Manchas e bordas podem diferir das frentes verificadas em campo.</small></p></section>
<section><h2>Meteorologia</h2><p>{context}</p>{"".join(meteorology)}</section>
<section><h2>Fontes e corte</h2><ul><li>Focos do Programa Queimadas/INPE, {escape(d['source'])}. O filtro usa a hora da detecção e exclui o instante final.</li>
<li>Reconstrução local de eventos com metodologia adaptada do Painel do Fogo/CENSIPAM. Os eventos e as frentes usam o subconjunto de sensores do acervo causal. As janelas de 6 h usam os IDs reconciliados no fechamento do dia.</li>
<li>Recorte de 300 km centrado em Santarém, limitado ao Pará. Áreas calculadas em projeção equivalente e dissolvidas antes da medição.</li></ul></section>
</main><dialog id="mapa"><form method="dialog"><button>Fechar</button></form><h2 id="titulo"></h2><figure><img id="imagem" alt="Mapa dos trechos numerados de expansão"><figcaption id="trechos"></figcaption></figure><a id="baixar" download>Baixar PNG</a></dialog>
<div id="tip" popover role="status"></div>
<script>
const tip=document.getElementById('tip'), dlg=document.getElementById('mapa'), maps={maps};
let active;
for(const b of document.querySelectorAll('.hint')) b.onclick=()=>{{
 if(active===b&&tip.matches(':popover-open')){{tip.hidePopover();active=null;return}}
 active=b;tip.textContent=b.dataset.tip;if(!tip.matches(':popover-open'))tip.showPopover();
 const r=b.getBoundingClientRect();tip.style.left=Math.max(8,Math.min(r.left,innerWidth-tip.offsetWidth-8))+'px';tip.style.top=(r.bottom+tip.offsetHeight+8<innerHeight?r.bottom+5:Math.max(8,r.top-tip.offsetHeight-5))+'px';
}};
for(const b of document.querySelectorAll('.map')) b.onclick=()=>{{
 const id=b.dataset.event,[src,caption]=maps[id];document.getElementById('titulo').textContent='Evento '+id;
 document.getElementById('imagem').src=src;document.getElementById('trechos').textContent=caption;
 const download=document.getElementById('baixar');download.href=src;download.download='evento-'+id+'.png';dlg.showModal();
}};
</script></body></html>"""

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("setores", type=Path)
    parser.add_argument("--acervo", type=Path, default=LOCAL/"boletins-acervo")
    parser.add_argument("--saida", type=Path, default=LOCAL/"boletins-gerados")
    parser.add_argument("--ate", type=date.fromisoformat, default=datetime.now(TZ).date()-timedelta(days=1))
    parser.add_argument("--dias", type=int, default=7)
    parser.add_argument("--janelas", action="store_true")
    parser.add_argument("--fim-6h", type=int, choices=(12,18))
    a = parser.parse_args()
    a.saida.mkdir(parents=True, exist_ok=True)
    for offset in reversed(range(a.dias)):
        generate(a.ate-timedelta(days=offset),(0,24),a.acervo,a.setores,a.saida)
    if a.fim_6h:
        generate(a.ate,(a.fim_6h-6,a.fim_6h),a.acervo,a.setores,a.saida)
    if a.janelas:
        for window in ((6,12),(12,18)):
            generate(a.ate,window,a.acervo,a.setores,a.saida)

if __name__ == "__main__":
    main()
