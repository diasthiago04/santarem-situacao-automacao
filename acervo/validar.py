import json
import math
from datetime import date, timedelta
from pathlib import Path
import sys

root, end, digest = Path(sys.argv[1]), date.fromisoformat(sys.argv[2]), Path(sys.argv[3])
def read(name):
    return json.loads((root / name).read_text(encoding="utf-8-sig"))

first = date(2026, 8, 1)
days = [(first+timedelta(days=i)).isoformat() for i in range((end-first).days+1)]
events = read("eventos-diarios.json")
assert [row["dia"] for row in events] == days
assert read("focos-dias.json") == days
counts = read("focos-contagens.json")
focus_classes = read("focos-classes.json")
ids = set()
last_area = 0
for row in events:
    day = row["dia"]
    data = read(f"evolucao/{day}.json")
    assert (root / f"perimetros/{day}.json").is_file()
    assert len(read(f"focos/{day}.json")) == counts[day]
    assert sum(focus_classes[day]) == counts[day]
    assert all(0 <= group["c"] <= 3 for group in data["eventos"])
    assert len(data["novo"]) == 4
    assert abs(sum(row["areaClasse"]) - row["area"]) < 0.001
    assert all(0 <= n <= row["eventos"] for n in row["eventosClasse"])
    ids.update(group["id"] for group in data["eventos"])
    assert row["eventos"] == len(ids)
    assert math.isfinite(row["area"]) and row["area"] >= last_area - 1e-7
    last_area = row["area"]
assert len(ids) > 0 and last_area > 0
files = [p for p in root.rglob("*") if p.is_file()]
assert len(files) <= 20000 and max(p.stat().st_size for p in files) < 25 * 1024 * 1024
status = {"ate": end.isoformat(), "dias": len(days), "eventos": len(ids),
          "area_km2": last_area, "origem_sha256": digest.read_text().strip()}
(root / "acervo-status.json").write_text(json.dumps(status) + "\n", encoding="utf-8")
print(json.dumps(status))

