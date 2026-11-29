"""Recover a verified Pages preview for an authorized production promotion."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
from pathlib import Path
import sys
from urllib.request import urlopen

root, run = map(Path, sys.argv[1:])
base = "https://teste-acervo.operacaoparaoeste.pages.dev/"
assets = ("situacao.js", "situacao.css", "analise-setor.js", "graficos.js")
starts = date(2026, 8, 1)

def download(rel, use_json=True):
    with urlopen(base + rel, timeout=40) as response:
        data = response.read()
    if use_json:
        json.loads(data)
    return data

for asset in assets:
    if download(asset, False) != (root / asset).read_bytes():
        raise ValueError(f"Preview content differs from this commit: {asset}")

if b'id="legenda-graficos"' not in download("",False):
    raise ValueError("Preview does not contain the territorial interface.")

manifest = download("acervo-status.json")
status = json.loads(manifest)
end = date.fromisoformat(status["ate"])
limit = (end-starts).days+1
if limit != status["dias"] or not 1 <= limit <= 6000:
    raise ValueError("Preview date range does not match its manifest.")
days = [(starts+timedelta(days=i)).isoformat() for i in range(limit)]
files = ["eventos-diarios.json", "focos-contagens.json", "focos-classes.json", "focos-dias.json"]
files.extend(f"{folder}/{day}.json" for folder in ("evolucao", "focos", "perimetros") for day in days)

def write(rel):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(download(rel))

with ThreadPoolExecutor(max_workers=8) as pool:
    list(pool.map(write, files))

if download("acervo-status.json") != manifest:
    raise ValueError("Preview changed while preparing the promotion.")
run.joinpath("data-final.txt").write_text(end.isoformat()+"\n",encoding="ascii")
run.joinpath("origem-sha256.txt").write_text(status["origem_sha256"]+"\n",encoding="ascii")

