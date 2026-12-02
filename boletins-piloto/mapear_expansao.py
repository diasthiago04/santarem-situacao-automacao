"""Mede e desenha a borda externa de expansão detectada no boletim piloto."""
import argparse
from collections import defaultdict
from datetime import date, datetime, time
import json
import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from pyproj import Transformer
from shapely import line_merge, union_all
from shapely.geometry import Point, Polygon, box, shape

from calcular import ASSETS, EVENTS, PROJECT, TZ, decode_polygons, projected, read, sectors
import base64
import re
import zlib


def parts(g, kind):
    if g.is_empty:
        return
    if g.geom_type == kind:
        yield g
    else:
        for p in getattr(g, "geoms", ()):
            yield from parts(p, kind)


def bordas(prior, recent, aoi):
    """Corta a borda original para não contar a costura nem fabricar bordas no recorte."""
    shells = union_all([Polygon(p.exterior) for p in parts(prior, "Polygon")])
    outside = shells.buffer(.05) if not shells.is_empty else shells
    margin = aoi.boundary.buffer(.05)
    lines, detached, added = [], [], []
    for poly in parts(recent, "Polygon"):
        if poly.intersection(prior).area <= .01:
            detached.append(poly.intersection(aoi))
            continue
        added.append(poly.difference(shells).intersection(aoi))
        line = poly.exterior.difference(outside).intersection(aoi).difference(margin)
        lines.extend(parts(line_merge(line), "LineString"))
    return [l for l in lines if l.length > .10], union_all(detached), union_all(added)


def root_of(parent, event):
    while event in parent:
        event = parent[event]
    return event


def prior_archive(day, candidates, archive_dir=EVENTS):
    """Vincula os polígonos dos dias anteriores às identidades do fechamento."""
    legacy = defaultdict(list)
    lineage = {}
    for filename in sorted((archive_dir/"evolucao").glob("*.json"), reverse=True):
        if filename.stem > day:
            continue
        frame = read(filename)
        for origin, target in frame["fusoes"]:
            lineage[origin] = target
        if filename.stem == day:
            continue
        for item in frame["eventos"]:
            event = root_of(lineage, item["id"])
            if event in candidates:
                legacy[event].extend(item["p"])
    return legacy, lineage


def background():
    code = re.search(r'"([^"]+)"', (ASSETS/"camadas.js").read_text(encoding="utf-8"))[1]
    fs = json.loads(zlib.decompress(base64.b64decode(code)))["features"]
    aoi = projected(shape(next(f for f in fs if f["properties"]["tipo"]=="recorte")["geometry"]))
    zones = [(f["properties"]["tipo"],f["properties"]["nome"],projected(shape(f["geometry"])))
             for f in fs if f["properties"]["tipo"] in {"uc","ti"} and f["geometry"]]
    roads = [projected(shape(f["geometry"])) for f in read(ASSETS/"territorial/rodovias.geojson")["features"] if f["geometry"]]
    return aoi, zones, roads


def map_event(event, geometry, dest, aoi, zones, roads, sector, day, hours="06h–18h"):
    old,recent,added,detached,lines,points = geometry
    x0,y0,x1,y1 = union_all(lines).bounds
    cx,cy = (x0+x1)/2,(y0+y1)/2
    span = max(x1-x0,y1-y0,3000)*.9
    visible = box(cx-span,cy-span,cx+span,cy+span)
    fig, ax = plt.subplots(figsize=(8,7),layout="constrained")
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#f8f9f4")

    def paint(g, color, alpha, z):
        if g.is_empty or not g.intersects(visible):
            return
        for p in parts(g.intersection(visible), "Polygon"):
            from matplotlib.path import Path as MPath
            from matplotlib.patches import PathPatch
            from shapely.geometry.polygon import orient
            p=orient(p)
            path=MPath.make_compound_path(*(MPath(list(r.coords),closed=True) for r in [p.exterior,*p.interiors]))
            ax.add_patch(PathPatch(path,facecolor=color,edgecolor="none",alpha=alpha,zorder=z))

    def stroke(g, color, width, style, z):
        if not g.intersects(visible):
            return
        components = [list(l.coords) for l in parts(g.intersection(visible), "LineString")]
        if components:
            ax.add_collection(LineCollection(components,colors=color,linewidths=width,linestyles=style,zorder=z))

    for tipo in ("uc","ti"):
        color = "#278163" if tipo=="uc" else "#7e5399"
        for k, _, g in zones:
            if k==tipo and g.intersects(visible):
                paint(g,color,.10,1)
                stroke(g.boundary,color,1,"solid",2)
    for road in roads:
        stroke(road,"#947858",1,"solid",3)
    for geom in sector.values():
        stroke(geom.boundary,"#6b7687",.9,"dashed",3)
    stroke(aoi.boundary,"#382e24",1.1,"dashdot",3)
    paint(old,"#828e90",.52,4)
    paint(added,"#f9aa46",.60,5)
    paint(detached,"#e4c87c",.55,5)
    for idx,line in enumerate(lines,1):
        stroke(line,"#d04220",2.8 if idx==1 else 1.7,"solid",7)
    xy=[(p.x,p.y) for p in points if visible.covers(p)]
    if xy:
        ax.scatter(*zip(*xy),s=9,color="#603325",zorder=6)
    ax.set(xlim=(cx-span,cx+span),ylim=(cy-span,cy+span),aspect="equal",xticks=[],yticks=[])
    ax.annotate("N",(.95,.94),(.95,.88),xycoords="axes fraction",textcoords="axes fraction",ha="center",
                fontsize=10,arrowprops=dict(arrowstyle="-|>",color="#243d31"))
    target=span*.35
    unit=10**math.floor(math.log10(target))
    tick=max(v*unit for v in (1,2,5,10) if v*unit<=target)
    sx,sy=cx-span*.9,cy-span*.88
    ax.plot([sx,sx+tick],[sy,sy],color="#243d31",lw=3,zorder=9)
    ax.text(sx,sy+span*.035,f"{tick/1000:g} km".replace(".",","),fontsize=9,zorder=9)
    fig.suptitle(f"Evento {event['id']} · expansão detectada",fontsize=16,fontweight="bold",color="#193d30")
    ax.set_title(f"{day[8:10]}/{day[5:7]}/{day[:4]} · {hours} (Santarém)  |  Maior trecho: {event['maior_borda_km']:.2f} km".replace(".",","),fontsize=10)
    to_ll=Transformer.from_crs("+proj=laea +lat_0=-2.438 +lon_0=-54.708 +ellps=GRS80",4326,always_xy=True)
    lon,lat=to_ll.transform(cx,cy)
    orientacao=", ".join(event["setores"]) or "Fora dos setores"
    ax.set_title(ax.get_title()+"\n"+f"{orientacao} · centro {abs(lat):.3f}° {'S' if lat<0 else 'N'}, {abs(lon):.3f}° O".replace(".",","),fontsize=10)
    handles=[Patch(fc="#bec6c5",label="Influência anterior"),Patch(fc="#f9bd73",label="Expansão conectada"),
             Patch(fc="#e4c87c",label="Mancha desconectada"),Line2D([],[],color="#d04220",lw=2,label="Borda medida"),
             Line2D([],[],marker="o",lw=0,color="#603325",label="Focos da janela"),
             Line2D([],[],color="#278163",label="UC federal"),Line2D([],[],color="#7e5399",label="Terra indígena"),
             Line2D([],[],color="#6b7687",ls="--",label="Setor"),Line2D([],[],color="#947858",label="Rodovia")]
    ax.legend(handles=handles,loc="upper center",bbox_to_anchor=(.5,-.03),ncols=3,fontsize=8,frameon=False)
    fig.canvas.draw()
    from matplotlib.transforms import Bbox
    occupied = []
    frame = ax.get_window_extent().padded(-30)
    for idx,line in enumerate(lines,1):
        point = line.interpolate(.5,normalized=True)
        px,py = ax.transData.transform((point.x,point.y))
        width = 12 + 7 * len(str(idx))
        for radius in range(15,240,8):
            for step in range(12):
                angle = math.pi/6*(step+1)
                dx,dy = radius*math.cos(angle),radius*math.sin(angle)
                label_box = Bbox.from_bounds(px+dx-width/2,py+dy-9,width,18)
                if frame.contains(label_box.x0,label_box.y0) and frame.contains(label_box.x1,label_box.y1) and not any(b.overlaps(label_box) for b in occupied):
                    break
            else:
                continue
            break
        else:
            raise ValueError(f"Sem espaço para rotular o trecho {idx} do evento {event['id']}.")
        occupied.append(label_box)
        ax.annotate(str(idx),(point.x,point.y),xytext=(dx*72/fig.dpi,dy*72/fig.dpi),textcoords="offset points",ha="center",va="center",
                    color="#8f2710",fontsize=8,fontweight="bold",zorder=8,
                    bbox=dict(boxstyle="round,pad=.18",fc="white",ec="#8f2710",lw=.55),
                    arrowprops=dict(arrowstyle="-",color="#8f2710",lw=.7,shrinkB=0))
    fig.savefig(dest,dpi=190,facecolor="white")
    plt.close(fig)


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument("data",type=date.fromisoformat)
    cli.add_argument("setores",type=Path)
    cli.add_argument("dados",type=Path)
    args=cli.parse_args()
    day=args.data.isoformat()
    report=read(args.dados)
    if report["dia"]!=day:
        raise ValueError("Data do boletim divergente.")
    inicio_dia=datetime.combine(args.data,time(),TZ).timestamp()
    start=datetime.combine(args.data,time(6),TZ).timestamp()
    fim_janela=datetime.combine(args.data,time(18),TZ).timestamp()
    end=datetime.fromisoformat(report["fim_exclusivo"]).timestamp()
    daily=read(EVENTS/"evolucao"/f"{day}.json")
    points=read(EVENTS/"ativos"/f"{day}.json")["focos"]
    aoi,zones,roads=background()
    sector={n:projected(g) for n,g in sectors(args.setores).items()}
    before,recent,times=defaultdict(list),defaultdict(list),defaultdict(list)
    for t,lat,lon,_,event in points:
        if start<=t<fim_janela:
            recent[event].append(Point(*PROJECT(lon,lat)))
        elif inicio_dia<=t<start:
            before[event].append(Point(*PROJECT(lon,lat)))
        if end-72*3600<=t<end:
            times[event].append(t)
    legacy,lineage=prior_archive(day,set(recent))
    today=defaultdict(list)
    for r in daily["eventos"]:
        today[root_of(lineage,r["id"])].extend(r["p"])
    derived, geometry = [], {}
    uncoupled=0
    for event,pts in recent.items():
        past=union_all([decode_polygons(legacy[event]),*(p.buffer(400,quad_segs=12).intersection(aoi) for p in before[event])])
        window=union_all([p.buffer(400,quad_segs=12) for p in pts])
        lines,detached,added=bordas(past,window,aoi)
        if not detached.is_empty and detached.area>0:
            uncoupled+=1
        if not lines:
            continue
        lines.sort(key=lambda l:l.length,reverse=True)
        whole=decode_polygons(today[event])
        ts=times[event]
        derived.append({"id":event,"dias_detectados_72h":len({datetime.fromtimestamp(t,TZ).date() for t in ts}),
                        "focos_causais_24h":sum(end-86400<=t<end for t in ts),"focos_janela":len(pts),
                        "ultima_deteccao":datetime.fromtimestamp(max(ts),TZ).isoformat(),
                        "influencia_dia_km2":whole.area/1e6,"maior_borda_km":lines[0].length/1000,
                        "bordas_km":[l.length/1000 for l in lines],"expansao_km2":added.area/1e6,
                        "desconectada_km2":detached.area/1e6})
        geometry[event]=(past,window,added,detached,lines,pts)
    derived.sort(key=lambda r:(-r["maior_borda_km"],-r["dias_detectados_72h"],-r["influencia_dia_km2"],r["id"]))
    directory=args.dados.parent/f"mapas-expansao-{day}"
    directory.mkdir(exist_ok=True)
    report["eventos"]=derived[:8]
    for event in report["eventos"]:
        geom=geometry[event["id"]]
        selected=geom[2]
        event["setores"]=[n for n,g in sector.items() if selected.intersection(g).area>0]
        event["areas_protegidas"]=[{"nome":n,"area_km2":selected.intersection(g).area/1e6,
                                   "borda_km":sum(line.intersection(g).length for line in geom[4])/1000}
                                  for _,n,g in zones if selected.intersection(g).area>0]
        file=f"evento-{event['id']}.png"
        map_event(event,geom,directory/file,aoi,zones,roads,sector,day)
        event["mapa"]=f"{directory.name}/{file}"
    report["expansao"]={"inicio":datetime.fromtimestamp(start,TZ).isoformat(),
                       "fim_exclusivo":datetime.fromtimestamp(fim_janela,TZ).isoformat(),
                       "eventos_com_borda":len(derived),"eventos_com_manchas_desconectadas":uncoupled,
                       "eventos_com_focos_na_janela":len(recent)}
    args.dados.write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    print("Eventos com borda:",len(derived),"mapas:",len(report["eventos"]))

if __name__=="__main__":
    main()
