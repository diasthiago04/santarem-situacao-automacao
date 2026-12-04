"""Publica uma série causal validada, confirmando o índice por último."""
import argparse
from base64 import b64encode
from datetime import date, timedelta
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

PREFIX = "evolucao-causal:"
INDEX = PREFIX + "indice"
LIMIT = 25 * 1024 * 1024
BATCH = 30 * 1024 * 1024
FOCUS_START = date(2026, 11, 29).isoformat()


def package(directory, previous):
    summary = json.loads((directory / "eventos-diarios.json").read_bytes())
    situation = json.loads((directory / "situacao.json").read_bytes())
    days = [row["dia"] for row in summary]
    if not days or days != [
        (date(2026, 8, 1) + timedelta(days=i)).isoformat() for i in range(len(days))
    ]:
        raise ValueError("Série causal sem sequência diária completa.")
    paths = ["eventos-diarios.json", "situacao.json"] + [
        f"{subdir}/{day}.json"
        for day in days for subdir in ("ativos", "evolucao", "perimetros")
    ]
    focus_days = json.loads((directory / "focos-dias.json").read_bytes())
    counts = json.loads((directory / "focos-contagens.json").read_bytes())
    classes = json.loads((directory / "focos-classes.json").read_bytes())
    if focus_days != [day for day in days if day >= FOCUS_START]:
        raise ValueError("Acervo de focos não cobre o mesmo corte da série diária.")
    for day in focus_days:
        rows = json.loads((directory / "focos" / f"{day}.json").read_bytes())
        if counts[day] != len(rows) or classes[day] != [sum(row[4] == i for row in rows) for i in range(4)]:
            raise ValueError(f"Contagem de focos incompatível em {day}.")
    paths += ["focos-dias.json", "focos-contagens.json", "focos-classes.json"]
    paths += [f"focos/{day}.json" for day in focus_days]
    index = {"referencia": situation["referencia"], "ate": days[-1], "arquivos": {}}
    if previous and (index["referencia"] < previous["referencia"] or
                     (index["referencia"] == previous["referencia"] and
                      "focos-dias.json" in previous["arquivos"])):
        return None, {}
    known = set(previous["arquivos"].values()) if previous else set()
    objects = {}
    for name in paths:
        data = (directory / name).read_bytes()
        digest = sha256(data).hexdigest()
        index["arquivos"][name] = digest
        if digest not in known and digest not in objects:
            packed = gzip.compress(data, compresslevel=6, mtime=0)
            if len(packed) > LIMIT:
                raise ValueError(f"{name} excede o limite por chave do KV.")
            objects[digest] = packed
    return index, objects


def request(base, token, path, method="GET", body=None, content_type="application/json"):
    query = Request(base + path, data=body, method=method, headers={
        "Authorization": f"Bearer {token}", "Content-Type": content_type,
    })
    with urlopen(query, timeout=120) as reply:
        return json.load(reply)


def publish(directory):
    account = os.environ["CLOUDFLARE_ACCOUNT_ID"]
    namespace = os.environ["KV_NAMESPACE_ID"]
    token = os.environ["CLOUDFLARE_API_TOKEN"]
    base = f"https://api.cloudflare.com/client/v4/accounts/{account}/storage/kv/namespaces/{namespace}"
    pointer = "/values/" + quote(INDEX, safe="")
    try:
        previous = request(base, token, pointer)
    except HTTPError as error:
        if error.code != 404:
            raise
        previous = None
    index, objects = package(directory, previous)
    if index is None:
        print("A série publicada já tem a mesma referência ou é mais recente.")
        return
    if len(objects) > 450:
        raise ValueError("O lote de evolução ultrapassa o orçamento de escritas no KV.")

    def upload(rows):
        result = request(base, token, "/bulk", "PUT", json.dumps(rows).encode())
        if not result.get("success") or (result.get("result") or {}).get("unsuccessful_keys"):
            raise RuntimeError("O KV não confirmou todos os arquivos. Índice anterior preservado.")

    rows, size = [], 0
    for digest, data in objects.items():
        value = b64encode(data).decode("ascii")
        if rows and size + len(value) > BATCH:
            upload(rows)
            rows, size = [], 0
        rows.append({"key": PREFIX + digest, "value": value, "base64": True})
        size += len(value)
    if rows:
        upload(rows)
    if not request(base, token, pointer, "PUT", json.dumps(index).encode()).get("success"):
        raise RuntimeError("O KV não confirmou o índice da Evolução.")
    print(f"Evolução até {index['ate']}. {len(objects)} arquivos publicados.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("diretorio", type=Path)
    parser.add_argument("--publicar", action="store_true")
    args = parser.parse_args()
    if args.publicar:
        publish(args.diretorio)
    else:
        index, objects = package(args.diretorio, None)
        print(f"{index['ate']}: {len(objects)} chaves únicas, "
              f"{sum(map(len, objects.values())):,} bytes compactados.")
