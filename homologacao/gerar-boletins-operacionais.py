"""Gera somente os boletins devidos no dia local, após confirmação do corte."""
import argparse
from datetime import datetime, timedelta, timezone
import csv
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
LOCAL = Path(os.environ.get("PAINEL_DADOS", ROOT / ".local")).resolve()
CACHE = LOCAL / "diarios-etapa2"
ASSETS = LOCAL / "homologacao-assets"
PUBLIC = LOCAL / "boletins-publicaveis"
SECTORS = LOCAL / "setores-boletins.kml"
TZ = ZoneInfo("America/Belem")
CURL = "curl.exe" if sys.platform == "win32" else "curl"
BASE = "https://dataserver-coids.inpe.br/queimadas/queimadas/focos/csv/diario/Brasil/"


def command(*args):
    subprocess.run(args, cwd=ROOT, check=True)


def latest(path, expected):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"data_hora_gmt","lat","lon","satelite"}.issubset(reader.fieldnames or []):
            raise ValueError(f"Campos ausentes no CSV {expected}.")
        maximum = None
        for row in reader:
            timestamp = datetime.fromisoformat(row["data_hora_gmt"]).replace(tzinfo=timezone.utc)
            if timestamp.date() != expected:
                raise ValueError(f"Data inesperada no CSV {expected}.")
            if maximum is None or timestamp > maximum:
                maximum = timestamp
    return maximum


def publish_current(archive):
    source = archive / "situacao.json"
    published = LOCAL / "eventos-causais" / "atual.json.gz"
    candidate = source.with_suffix(".json.gz")
    with source.open(encoding="utf-8") as stream:
        frame = json.load(stream)
    if published.is_file():
        with gzip.open(published,"rt",encoding="utf-8") as stream:
            previous = json.load(stream)
        if frame["referencia"] < previous["referencia"] or (
            frame["referencia"] == previous["referencia"] and "acrescentada" in previous
        ):
            return
    from shapely import make_valid, union_all
    from shapely.geometry import shape
    from shapely.geometry.polygon import Polygon

    date_key = datetime.fromtimestamp(frame["referencia"],TZ).date().isoformat()
    daily = json.loads((archive/"perimetros"/f"{date_key}.json").read_text(encoding="utf-8"))
    added = [polygon for chunk in daily for polygon in chunk]
    cumulative = make_valid(shape({"type":"MultiPolygon","coordinates":frame.pop("acumulada")}))
    new_area = union_all([make_valid(Polygon(poly[0],poly[1:])) for poly in added])
    previous_area = cumulative.difference(new_area)
    def polygons(geom):
        if geom.geom_type == "Polygon" and not geom.is_empty:
            yield (tuple(geom.exterior.coords), *(tuple(r.coords) for r in geom.interiors))
        else:
            for component in getattr(geom,"geoms",()):
                yield from polygons(component)
    frame.pop("p",None)
    frame["anteriores"] = list(polygons(previous_area))
    frame["acrescentada"] = added
    with gzip.GzipFile(candidate,"wb",compresslevel=6,mtime=0) as zipped:
        zipped.write(json.dumps(frame,separators=(",",":"),allow_nan=False).encode("utf-8"))
    if candidate.stat().st_size > 25 * 1024 * 1024:
        raise ValueError("Quadro de eventos excede o limite do Cloudflare.")
    for folder in (LOCAL/"eventos-causais", ASSETS/"eventos-causais"):
        folder.mkdir(parents=True, exist_ok=True)
        target = folder/"atual.json.gz"
        staged = folder/".atual.tmp"
        shutil.copyfile(candidate,staged)
        staged.replace(target)


def run(auto_now, offline=False, only_daily=False):
    day = auto_now.date()
    midnight = datetime.combine(day, datetime.min.time(), TZ)
    yesterday = day-timedelta(days=1)
    due = [(yesterday,(0,24),midnight+timedelta(minutes=11))]
    if not only_daily:
        for report_day in (yesterday, day):
            start = datetime.combine(report_day, datetime.min.time(), TZ)
            for hour in (12,18):
                scheduled = start + timedelta(hours=hour,minutes=11)
                if auto_now - scheduled <= timedelta(hours=24):
                    due.append((report_day,(hour-6,hour),scheduled))
    jobs = []
    marker = LOCAL / "boletins-ja-publicados.json"
    published = set(json.loads(marker.read_text(encoding="utf-8"))) if marker.is_file() else set()
    for report_day, hours, scheduled in due:
        suffix = "diario" if hours == (0,24) else f"6h-{hours[1]:02d}00"
        name = f"{report_day}-{suffix}.zip"
        if auto_now >= scheduled and name not in published and not (PUBLIC/name).is_file():
            jobs.append((report_day,hours,scheduled-timedelta(minutes=11),name))
    if not jobs:
        return

    CACHE.mkdir(parents=True,exist_ok=True)
    PUBLIC.mkdir(parents=True,exist_ok=True)
    utc_today = auto_now.astimezone(timezone.utc).date()
    first = min(datetime(2026,11,28,tzinfo=timezone.utc).date(),utc_today)
    coverage = {}
    for offset in range((utc_today-first).days+1):
        utc_day = first+timedelta(days=offset)
        name = f"focos_diario_br_{utc_day:%Y%m%d}.csv"
        target = CACHE/name
        if target.is_file() and utc_day < utc_today-timedelta(days=1):
            continue
        candidate = target if offline else target.with_suffix(".part")
        if not offline:
            command(CURL,"-fsSL","--max-time","60","--output",str(candidate),BASE+name)
        maximum = latest(candidate,utc_day)
        if maximum is None:
            raise ValueError(f"Sem detecções no arquivo nacional de {utc_day}.")
        if not offline:
            candidate.replace(target)
        coverage[utc_day] = maximum

    ready = []
    for report_day,hours,cut,name in jobs:
        cut_utc = cut.astimezone(timezone.utc)
        last = coverage.get(cut_utc.date())
        if last and last >= cut_utc:
            ready.append((report_day,hours,cut,name))
        else:
            print(f"{name}: aguardando cobertura INPE até {cut.isoformat()}.",flush=True)
    if not ready:
        return

    with TemporaryDirectory(prefix="boletins-operacionais-",dir=LOCAL) as temp:
        temp = Path(temp)
        capture = temp/"captura"
        capture.mkdir()
        shutil.copyfile(ASSETS/"camadas.js",capture/"camadas.js")
        # Reconstitui apenas até o corte de cada boletim. O limiar é inclusivo
        # no exportador causal, portanto o instante de corte fica de fora.
        for report_day,hours,cut,name in ready:
            archive = temp/"acervo"
            snapshot = {"focos":{"lote":(cut-timedelta(seconds=1)).isoformat(),
                                  "atualizado":auto_now.isoformat(),"pontos":[]}}
            (capture/"snapshot.json").write_text(json.dumps(snapshot),encoding="utf-8")
            command(sys.executable,"-B","acervo/exportar-causal.py","acervo/focos-base.csv.gz",str(CACHE),str(capture),str(archive))
            command(sys.executable,"-B","acervo/validar-causal.py",str(archive))
            args = [sys.executable,"-B","homologacao/gerar-boletins.py",str(SECTORS),
                    "--acervo",str(archive),"--saida",str(temp),"--ate",report_day.isoformat()]
            if hours == (0,24):
                args += ["--dias","1"]
            else:
                args += ["--dias","0","--fim-6h",str(hours[1])]
            command(*args)
            if not offline:
                publish_current(archive)
            (temp/name).rename(PUBLIC/name)
            print(f"{name} registrado.",flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reproduzir", type=datetime.fromisoformat,
                        help="Reprocessa um horário passado com arquivos locais, sem alterar o quadro atual.")
    parser.add_argument("--somente-diario", action="store_true")
    args = parser.parse_args()
    if args.reproduzir and (args.reproduzir.tzinfo is None or not os.environ.get("PAINEL_DADOS")):
        parser.error("--reproduzir exige horário com fuso e um diretório PAINEL_DADOS explícito")
    run(args.reproduzir.astimezone(TZ) if args.reproduzir else datetime.now(TZ),
        offline=bool(args.reproduzir), only_daily=args.somente_diario)
