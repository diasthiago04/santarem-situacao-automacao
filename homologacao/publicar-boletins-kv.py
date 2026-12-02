"""Publica ZIPs validados no Workers KV privado de homologação."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen
from zipfile import ZipFile
from zoneinfo import ZoneInfo

PREFIX = "homologacao:boletins:"
NAME = re.compile(r"(\d{4}-\d{2}-\d{2})-(diario|6h-(12|18)00)\.zip")
LIMIT = 25 * 1024 * 1024


def kv(key, value=None, ttl=None):
    base = "https://api.cloudflare.com/client/v4/accounts/"
    account = os.environ["CF_ACCOUNT"]
    namespace = os.environ["CF_NAMESPACE"]
    url = f"{base}{account}/storage/kv/namespaces/{namespace}/values/{quote(PREFIX+key, safe='')}"
    if ttl is not None:
        url += f"?expiration_ttl={ttl}"
    request = Request(url, data=value, method="PUT" if value is not None else "GET",
                      headers={"Authorization": "Bearer " + os.environ["CF_TOKEN"],
                               "Content-Type": "application/octet-stream"})
    try:
        with urlopen(request, timeout=90) as response:
            data = response.read()
    except HTTPError as error:
        if value is None and error.code == 404:
            return None
        raise RuntimeError(f"Workers KV retornou HTTP {error.code}.") from None
    if value is not None and not json.loads(data).get("success"):
        raise RuntimeError("Workers KV não confirmou a gravação.")
    return data


def validate(path):
    match = NAME.fullmatch(path.name)
    if not match or not 0 < path.stat().st_size <= LIMIT:
        raise ValueError("Nome ou tamanho de boletim inválido.")
    with ZipFile(path) as package:
        document = path.with_suffix(".html").name
        if package.namelist() != [document] or package.testzip():
            raise ValueError("Pacote de boletim inválido.")
        if "Operação Pará Oeste" not in package.read(document).decode("utf-8"):
            raise ValueError("HTML do boletim incompleto.")
    day, kind, hour = match.groups()
    return {"arquivo": path.name, "data": day, "tipo": "6h" if hour else kind,
            "hora": f"{hour}:00" if hour else None}


def index():
    raw = kv("index")
    return json.loads(raw)["boletins"] if raw else []


def main(mode, root):
    entries = index()
    if mode == "existentes":
        (root / "boletins-ja-publicados.json").write_text(
            json.dumps([item["arquivo"] for item in entries]), encoding="utf-8")
        return
    if mode != "publicar":
        raise ValueError("Operação desconhecida.")
    today = datetime.now(ZoneInfo("America/Belem")).date()
    first = (today - timedelta(days=7)).isoformat()
    listed = {item["arquivo"]: item for item in entries if first <= item["data"] <= today.isoformat()}
    changed = len(listed) != len(entries)
    for path in sorted((root / "boletins-publicaveis").glob("*.zip")):
        item = validate(path)
        if path.name in listed or not first <= item["data"] <= today.isoformat():
            continue
        kv(path.name, path.read_bytes(), ttl=10*86400)
        listed[path.name] = item
        changed = True
        print(f"{path.name} gravado no KV.", flush=True)
    if changed:
        values = sorted(listed.values(), key=lambda item: (item["data"],item["hora"] or "99:99"), reverse=True)
        kv("index", json.dumps({"boletins": values}, separators=(",", ":")).encode())
    print(f"Índice de homologação: {len(listed)} boletins.")


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
