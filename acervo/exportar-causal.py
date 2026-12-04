"""Exporta quadros causais de eventos para uma captura local do painel."""
import argparse
import base64
import csv
from collections import defaultdict
from datetime import date, datetime, time, timedelta
import gzip
from itertools import groupby
import json
from math import floor
from pathlib import Path
import re
from zoneinfo import ZoneInfo
import zlib

from pyproj import Transformer
from shapely import make_valid, prepare, union_all
from shapely.geometry import MultiPolygon, Point, box, mapping, shape
from shapely.ops import transform

LOCAL = ZoneInfo("America/Belem")
UTC = ZoneInfo("UTC")
START = date(2026, 8, 1)
SENSORS = {"AQUA_M-T", "TERRA_M-M", "NPP-375", "NOAA-20", "NOAA-21"}
PROJECTION = "+proj=laea +lat_0=-2.438 +lon_0=-54.708 +ellps=GRS80 +units=m"


def local_midnight(day):
    return datetime.combine(day, time(), LOCAL).timestamp()


def polygons(g):
    if g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [mapping(g)["coordinates"]]
    return [p for part in getattr(g, "geoms", ()) for p in polygons(part)]


def clip(geometry, mask):
    if mask.covers(geometry):
        return geometry
    return geometry.intersection(mask) if mask.intersects(geometry) else MultiPolygon()


def dump(path, value):
    path.write_text(json.dumps(value, separators=(",", ":"), allow_nan=False), encoding="utf-8")


def detections(base, daily_paths, recent, cutoff, sensors=SENSORS, start=START):
    points = set()
    earliest = local_midnight(start)
    paths = [base, *daily_paths]
    for path in paths:
        opener = gzip.open if path.suffix == ".gz" else Path.open
        with opener(path, "rt", encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                sat = row["satelite"]
                if sensors is not None and sat not in sensors:
                    continue
                y, x = float(row["lat"]), float(row["lon"])
                if not (-5.4 <= y <= .6 and -57.8 <= x <= -51.6):
                    continue
                t = datetime.fromisoformat(row["data_hora_gmt"]).replace(tzinfo=UTC).timestamp()
                if earliest <= t <= cutoff:
                    points.add((t, y, x, sat))
    points.update((t, y, x, sat) for t, y, x, sat, *_ in recent
                  if (sensors is None or sat in sensors) and earliest <= t <= cutoff)
    return sorted(points)


def export_focus(out, files, snapshot, cutoff, end, boundaries):
    first = date(2026, 11, 29)
    recorte, *zones = boundaries
    for geometry in boundaries:
        prepare(geometry)
    out.joinpath("focos").mkdir(exist_ok=True)
    daily = {
        (first + timedelta(days=i)).isoformat(): []
        for i in range((end - first).days + 1)
    }
    counts = {day: [0, 0, 0, 0] for day in daily}
    seen = set()
    for seconds, lat, lon, sensor in detections(files[0], files[1:], snapshot, cutoff, None, first):
        if not recorte.covers(Point(lon, lat)):
            continue
        lat, lon = round(lat, 5), round(lon, 5)
        focus = (seconds, lat, lon, sensor)
        if focus in seen:
            continue
        seen.add(focus)
        point = Point(lon, lat)
        territory = next((i for i in (3, 2, 1) if zones[i-1].covers(point)), 0)
        day = datetime.fromtimestamp(seconds, LOCAL).date().isoformat()
        daily[day].append([*focus, territory])
        counts[day][territory] += 1
    for day, rows in daily.items():
        dump(out / "focos" / f"{day}.json", rows)
    dump(out / "focos-dias.json", list(daily))
    dump(out / "focos-classes.json", counts)
    dump(out / "focos-contagens.json", {day: sum(row) for day, row in counts.items()})


class EventGraph:
    def __init__(self):
        self.node = []
        self.grid = defaultdict(list)
        self.pending = {}
        self.identity = {}
        self.next_id = 0
        self.merges = []
        self.new = defaultdict(list)
        self.assigned = []

    def root(self, i):
        while self.node[i][0] != i:
            self.node[i][0] = self.node[self.node[i][0]][0]
            i = self.node[i][0]
        return i

    def join(self, i, j):
        a, b = self.root(i), self.root(j)
        if a == b:
            return
        if self.node[a][1] < self.node[b][1]:
            a, b = b, a
        self.node[b][0] = a
        self.node[a][1] += self.node[b][1]
        self.pending.setdefault(a, []).extend(self.pending.pop(b, []))
        ai, bi = self.identity.get(a), self.identity.pop(b, None)
        if ai and bi:
            lo, hi = sorted((ai, bi))
            self.identity[a] = lo
            self.merges.append([hi, lo])
        elif bi:
            self.identity[a] = bi

    def add_batch(self, t, batch):
        start = len(self.node)
        for record, x, y in batch:
            cell = floor(x / 800), floor(y / 800)
            i = len(self.node)
            self.node.append([i, 1, t, x, y, record])
            self.pending[i] = [i]
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for j in reversed(self.grid.get((cell[0] + dx, cell[1] + dy), ())):
                        _, _, jt, jx, jy, _ = self.node[j]
                        if t - jt > 120 * 3600:
                            break
                        if (x - jx) ** 2 + (y - jy) ** 2 <= 800 ** 2:
                            self.join(i, j)
            self.grid[cell].append(i)
        for root in sorted({self.root(i) for i in range(start, len(self.node))}):
            pending = self.pending.get(root, [])
            identity = self.identity.get(root)
            if not identity and len(pending) >= 3:
                geom = union_all([self.buffer(i) for i in pending])
                if geom.area >= 1e6:
                    self.next_id += 1
                    identity = self.identity[root] = self.next_id
            if identity and pending:
                self.pending.pop(root)
                self.new[identity].extend(self.buffer(i) for i in pending)
                self.assigned.extend(pending)

    def buffer(self, i):
        _, _, _, x, y, _ = self.node[i]
        return Point(x, y).buffer(400, quad_segs=12)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("diarios", type=Path)
    parser.add_argument("captura", type=Path)
    parser.add_argument("saida", type=Path)
    parser.add_argument("--exportar-focos", action="store_true")
    args = parser.parse_args()
    to_m = Transformer.from_crs(4326, PROJECTION, always_xy=True).transform
    to_ll = Transformer.from_crs(PROJECTION, 4326, always_xy=True).transform
    encoded = re.search(r'CAMADAS_FOGO\s*=\s*"([^"]+)"', (args.captura / "camadas.js").read_text(encoding="utf-8"))[1]
    features = json.loads(zlib.decompress(base64.b64decode(encoded)))["features"]
    raw = {f["properties"]["tipo"]: f["geometry"] for f in features}
    recorte = make_valid(transform(to_m, shape(raw["recorte"])))
    prepare(recorte)
    zones = [None] * 4
    rest = recorte
    for c in (3, 2, 1):
        zones[c] = rest.intersection(make_valid(transform(to_m, shape(raw[f"zona{c}"]))))
        rest = rest.difference(zones[c])
    zones[0] = rest
    for zone in zones:
        prepare(zone)
    snapshot = json.loads((args.captura / "snapshot.json").read_text(encoding="utf-8"))["focos"]
    cutoff = datetime.fromisoformat(snapshot["lote"]).timestamp()
    updated = datetime.fromisoformat(snapshot["atualizado"]).timestamp()
    end = datetime.fromtimestamp(cutoff, LOCAL).date()
    required = date(2026, 11, 28)
    files = []
    while required <= datetime.fromtimestamp(cutoff, UTC).date():
        path = args.diarios / f"focos_diario_br_{required:%Y%m%d}.csv"
        if not path.is_file():
            raise ValueError(f"CSV obrigatório ausente: {path}")
        files.append(path)
        required += timedelta(days=1)
    points = detections(args.base, files, snapshot["pontos"], cutoff)
    graph = EventGraph()
    batches = iter(groupby(points, key=lambda p: p[0]))
    t, batch = next(batches, (float("inf"), ()))
    accumulated = {}
    tile_size = 25000
    area = [0.0] * 4
    ids = [set() for _ in zones]
    latest = {}
    stats = []
    for folder in ("perimetros", "evolucao", "ativos"):
        (args.saida / folder).mkdir(parents=True, exist_ok=True)

    def spatial(g):
        return polygons(transform(to_ll, g)) if not g.is_empty else []

    def status(boundary):
        relevant = []
        orange = []
        keys = []
        for i in graph.assigned:
            _, _, ts, _, _, p = graph.node[i]
            if boundary - ts > 72 * 3600:
                continue
            event = graph.identity[graph.root(i)]
            g = graph.buffer(i)
            if not recorte.intersects(g):
                continue
            keys.append([*p, event])
            recent = boundary - ts <= 24 * 3600
            if recent:
                orange.append(g)
        for event, ts in latest.items():
            age = (boundary - ts) / 3600
            relevant.append([event, ts, "ativo" if age <= 24 else "observacao" if age <= 72 else "semRecente"])
        return {"p": spatial(clip(union_all(orange), recorte)), "eventos": relevant, "focos": keys}

    day = START
    while day <= end:
        limit = min(local_midnight(day + timedelta(days=1)), cutoff)
        while t < limit or (limit == cutoff and t == cutoff):
            projected = []
            for hit in batch:
                _, y, x, _ = hit
                mx, my = to_m(x, y)
                if mx * mx + my * my <= 320000 ** 2:
                    projected.append((hit, mx, my))
            graph.add_batch(t, projected)
            t, batch = next(batches, (float("inf"), ()))
        current = []
        for event, buffers in graph.new.items():
            geom = clip(union_all(buffers), recorte)
            if geom.area > 1e-4:
                current.append((event, geom))
        frame = []
        for event, geom in current:
            for c, zone in enumerate(zones):
                part = clip(geom, zone)
                if part.area > 1e-4:
                    ids[c].add(event)
                    frame.append({"id": event, "c": c, "p": [spatial(part)]})
        for origin, target in graph.merges:
            for group in ids:
                if origin in group:
                    group.remove(origin)
                    group.add(target)
            if origin in latest:
                latest[target] = max(latest.get(target, 0), latest.pop(origin))
        # Current roots are used for classification. Assignments made on later days
        # remain absent from previously written frames.
        for i in graph.assigned:
            _, _, ts, _, _, _ = graph.node[i]
            if ts < limit - 72 * 3600:
                continue
            event = graph.identity[graph.root(i)]
            if any(event in group for group in ids):
                latest[event] = max(latest.get(event, 0), ts)
        tile_parts = defaultdict(list)
        for _, geom in current:
            left, bottom, right, top = geom.bounds
            for x in range(floor(left / tile_size), floor(right / tile_size) + 1):
                for y in range(floor(bottom / tile_size), floor(top / tile_size) + 1):
                    key = x, y
                    cell = box(x * tile_size, y * tile_size, (x + 1) * tile_size, (y + 1) * tile_size)
                    part = geom.intersection(cell)
                    if part.area > 0:
                        tile_parts[key].append(part)
        new_by_zone = [[] for _ in zones]
        increments = []
        for key, parts in tile_parts.items():
            today = union_all(parts)
            prior = accumulated.get(key)
            increment = today if prior is None else today.difference(prior)
            if increment.area <= 0:
                continue
            accumulated[key] = today if prior is None else prior.union(today)
            increments.append(spatial(increment))
            for c, zone in enumerate(zones):
                part = clip(increment, zone)
                if part.area > 0:
                    area[c] += part.area / 1e6
                    new_by_zone[c].append(spatial(part))
        day_str = day.isoformat()
        dump(args.saida / "evolucao" / f"{day_str}.json", {"eventos": frame, "novo": new_by_zone, "fusoes": graph.merges})
        dump(args.saida / "perimetros" / f"{day_str}.json", increments)
        dump(args.saida / "ativos" / f"{day_str}.json", status(limit))
        stats.append({"dia": day_str, "eventos": len(set.union(*ids)), "area": sum(area),
                      "eventosClasse": [len(g) for g in ids], "areaClasse": area.copy()})
        graph.merges.clear()
        graph.new.clear()
        if len(stats) % 15 == 0:
            print(day_str, stats[-1]["eventos"], flush=True)
        day += timedelta(days=1)
    dump(args.saida / "eventos-diarios.json", stats)
    dump(args.saida / "situacao.json", {**status(cutoff), "referencia": cutoff, "captura": updated, "acumulada": spatial(union_all(list(accumulated.values())))})
    if args.exportar_focos:
        boundaries = [make_valid(shape(raw[name])) for name in ("recorte", "zona1", "zona2", "zona3")]
        export_focus(args.saida, files, snapshot["pontos"], cutoff, end, boundaries)
    print(end, stats[-1], flush=True)


if __name__ == "__main__":
    main()
