"""Atualiza o acervo e a previsão GWIS, reutilizando os pesos terrestres validados."""
from collections import defaultdict
from datetime import datetime
from importlib import import_module
from pathlib import Path
from zoneinfo import ZoneInfo
import argparse
import json
import numpy as np

gwis = import_module("coletar-gwis")
KEYS = {"fwi", "isi", "dc"}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("anterior", type=Path)
    parser.add_argument("saida", type=Path)
    parser.add_argument("--revalidar", action="store_true")
    args = parser.parse_args()
    old = json.loads(args.anterior.read_text(encoding="utf-8"))
    today = datetime.now(ZoneInfo("America/Belem")).date()
    if old["referencia"] > today.isoformat() or (old["referencia"] == today.isoformat() and not args.revalidar):
        return
    args.cache.mkdir(parents=True, exist_ok=True)
    from datetime import date
    gwis.collect(args.cache, date.fromisoformat(old["referencia"]), today)
    manifest = json.loads((args.cache / "manifesto.json").read_text(encoding="utf-8"))
    if any(old["grade"][k] != v for k, v in manifest["grade"].items()):
        raise ValueError("A grade GWIS mudou. É necessário recalcular a máscara.")
    valid = np.asarray(old["grade"]["pesos"]) > 0
    by_day = defaultdict(dict)
    for key, day, _ in manifest["fontes"]:
        values = gwis.read(args.cache / f"{day}-{key}.tif").ravel()
        by_day[day][key] = np.where(valid & np.isfinite(values), np.round(values.astype(float), 4), None).tolist()
    ref = today.isoformat()
    complete = {d: {"dia": d, "valores": v} for d, v in by_day.items() if set(v) == KEYS}
    forecast = [row for d, row in sorted(complete.items()) if d >= ref]
    if len(forecast) < 3 or forecast[0]["dia"] != ref:
        raise ValueError("Previsão GWIS incompleta. Mantida a última versão.")
    history = {row["dia"]: row for row in old["historico"]}
    history.update({d: row for d, row in complete.items() if d < ref})
    result = {**old, "referencia": ref, "historico": list(dict(sorted(history.items())).values()), "previsao": forecast}
    args.saida.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    print(ref, len(forecast), "dias de previsão GWIS validados")

if __name__ == "__main__":
    main()
