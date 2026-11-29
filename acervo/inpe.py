"""Prepare the local subset of the INPE archive for the daily reconstruction."""
import argparse
import csv
from datetime import date, datetime, time, timedelta, timezone
import gzip
import hashlib
from io import TextIOWrapper
from pathlib import Path
import shutil
import time as clock
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

BASE = "https://dataserver-coids.inpe.br/queimadas/queimadas/focos/csv/diario/Brasil/"
LOCAL = ZoneInfo("America/Belem")
UTC = timezone.utc
START = date(2026, 8, 1)
BASE_END = date(2026, 11, 27)
FIELDS = ("id", "lat", "lon", "data_hora_gmt", "satelite")

def boundary(day):
    return datetime.combine(day, time(), LOCAL).astimezone(UTC)

def reduce_csv(source, target, lower, upper, expected=None):
    reader = csv.DictReader(source)
    if not reader.fieldnames or not set(FIELDS).issubset(reader.fieldnames):
        raise ValueError("Cabecalho de focos do INPE inesperado.")
    count = 0
    last = None
    for row in reader:
        timestamp = datetime.fromisoformat(row["data_hora_gmt"].strip()).replace(tzinfo=UTC)
        if expected is not None and timestamp.date() != expected:
            raise ValueError(f"CSV diario contem observacao fora de {expected}.")
        count += 1
        if last is None or timestamp > last:
            last = timestamp
        if not lower <= timestamp < upper:
            continue
        lat, lon = float(row["lat"]), float(row["lon"])
        if -5.4 <= lat <= .6 and -57.8 <= lon <= -51.6:
            target.writerow([row["id"].strip(), lat, lon, timestamp.strftime("%Y-%m-%d %H:%M:%S"), row["satelite"].strip()])
    if expected is not None and (not count or last.hour < 21):
        raise ValueError(f"Arquivo nacional de {expected} nao tem observacoes ate 21 UTC.")

def seed(folder, output):
    files = sorted(folder.glob("focos_mensal_br_20260[89].csv")) + sorted(folder.glob("focos_mensal_br_20261[01].csv"))
    if len(files) != 4:
        raise ValueError("Inclua os quatro CSVs mensais de agosto a novembro de 2026.")
    with gzip.open(output, "wt", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(FIELDS)
        for source in files:
            with source.open(encoding="utf-8-sig", newline="") as rows:
                reduce_csv(rows, writer, boundary(START), boundary(BASE_END + timedelta(days=1)))

def download(day, target):
    temp = target.with_suffix(".tmp")
    for attempt in range(3):
        try:
            with urlopen(Request(BASE + target.name,headers={"User-Agent":"DGEO-Santarem/2"}),timeout=50) as response:
                with TextIOWrapper(response, encoding="utf-8-sig", newline="") as raw, temp.open("w", encoding="utf-8", newline="") as stream:
                    writer = csv.writer(stream, lineterminator="\n")
                    writer.writerow(FIELDS)
                    reduce_csv(raw,writer,boundary(BASE_END + timedelta(days=1)),datetime.max.replace(tzinfo=UTC),day)
            temp.replace(target)
            return
        except (OSError, ValueError) as exc:
            if attempt == 2:
                raise RuntimeError(f"CSV oficial {day} indisponivel ou incompleto.") from exc
            clock.sleep(3 * (attempt+1))

def prepare(seed_path, cache, work, end):
    if end < BASE_END:
        end = BASE_END
    monthly = work / "mensais"
    daily = work / "diarios"
    for folder in (monthly,daily,cache):
        folder.mkdir(parents=True,exist_ok=True)
    with gzip.open(seed_path,"rb") as source, (monthly/"focos_mensal_br_base.csv").open("wb") as target:
        shutil.copyfileobj(source,target)
    # A local day ends at 03 UTC on the following UTC date.
    day = BASE_END + timedelta(days=1)
    while end > BASE_END and day <= end + timedelta(days=1):
        name = f"focos_diario_br_{day:%Y%m%d}.csv"
        cached = cache / name
        if not cached.exists() or day > end - timedelta(days=5):
            download(day,cached)
        shutil.copyfile(cached,daily/name)
        day += timedelta(days=1)
    digest=hashlib.sha256()
    for p in sorted(monthly.glob("*.csv")) + sorted(daily.glob("*.csv")):
        digest.update(p.name.encode())
        with p.open("rb") as f:
            for block in iter(lambda: f.read(1<<20), b""):
                digest.update(block)
    (work/"data-final.txt").write_text(end.isoformat()+"\n",encoding="ascii")
    (work/"origem-sha256.txt").write_text(digest.hexdigest()+"\n",encoding="ascii")
    print(f"Acervo local contiguo ate {end}; CSVs oficiais validados.")

if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--seed",required=True,type=Path)
    p.add_argument("--capture-seed",type=Path)
    p.add_argument("--cache",type=Path,default=Path(".inpe-cache"))
    p.add_argument("--work",type=Path,default=Path(".acervo-run"))
    p.add_argument("--end",type=date.fromisoformat)
    a=p.parse_args()
    if a.capture_seed:
        seed(a.capture_seed,a.seed)
    else:
        # Wait for the full UTC file that contains the last three local hours.
        latest=datetime.now(UTC).date()-timedelta(days=2)
        if a.end and a.end>latest:
            p.error("A data final exige o CSV UTC completo do dia seguinte.")
        prepare(a.seed,a.cache,a.work,a.end or latest)
