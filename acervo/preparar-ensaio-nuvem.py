"""Prepara apenas os insumos públicos para validar o acervo causal na nuvem."""
import argparse
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import subprocess
from zipfile import ZipFile

PAGES = "https://operacaoparaoeste.pages.dev"
INPE = "https://dataserver-coids.inpe.br/queimadas/queimadas/focos/csv/diario/Brasil"
ROOT = Path(__file__).resolve().parents[1]

def download(url, target):
    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--retry", "2",
                    "--max-time", "90", "--output", str(target), url], check=True)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("destino", type=Path)
    parser.add_argument("--snapshot", type=Path)
    args = parser.parse_args()
    snapshot = args.destino / "captura" / "snapshot.json"
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    daily = args.destino / "diarios"
    daily.mkdir(exist_ok=True)
    with ZipFile(ROOT/"acervo/site-base.zip") as archive:
        (snapshot.parent/"camadas.js").write_bytes(archive.read("camadas.js"))
    if args.snapshot:
        shutil.copyfile(args.snapshot, snapshot)
    else:
        download(PAGES+"/api/situacao", snapshot)
    focos = json.loads(snapshot.read_text(encoding="utf-8"))["focos"]
    end = datetime.fromisoformat(focos["lote"]).astimezone(timezone.utc).date()
    if not isinstance(focos["pontos"], list) or not focos["pontos"]:
        raise ValueError("A fonte de focos não retornou dados válidos.")
    day = date(2026, 11, 28)
    while day <= end:
        name = f"focos_diario_br_{day:%Y%m%d}.csv"
        download(f"{INPE}/{name}", daily/name)
        day += timedelta(days=1)
    print(f"Insumos oficiais preparados até o lote {focos['lote']}.",flush=True)

if __name__=="__main__":
    main()
