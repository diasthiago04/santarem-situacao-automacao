"""Identifica a rodada IFS de 00 ou 12 UTC com horizonte de sete dias."""
from datetime import datetime, timedelta, timezone
import subprocess

now = datetime.now(timezone.utc)
base = now.replace(hour=12 if now.hour >= 12 else 0, minute=0, second=0, microsecond=0)
for hours in (0, 12, 24, 36):
    run = base - timedelta(hours=hours)
    cycle = run.strftime("%Y%m%d%H")
    url = (f"https://data.ecmwf.int/forecasts/{run:%Y%m%d/%H}z/ifs/0p1/oper/"
           f"{cycle}0000-168h-oper-fc-sfc.index")
    result = subprocess.run(["curl", "--fail", "--silent", "--max-time", "10", url],
                            stdout=subprocess.DEVNULL)
    if result.returncode == 0:
        print(cycle)
        break
else:
    raise SystemExit("Nenhuma rodada IFS completa disponível.")
