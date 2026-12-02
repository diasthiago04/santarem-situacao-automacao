"""Gera o quadro diário da Situação Atual no formato consumido pelo painel."""
import argparse
from datetime import datetime
import gzip
import json
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Belem")


def compactar(archive, frame, candidate):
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("acervo", type=Path)
    parser.add_argument("saida", type=Path)
    options = parser.parse_args()
    frame = json.loads((options.acervo / "situacao.json").read_text(encoding="utf-8"))
    compactar(options.acervo, frame, options.saida)
