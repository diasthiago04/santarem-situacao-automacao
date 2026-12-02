"""Valida e, com autorização explícita, grava análises públicas na homologação."""
import argparse
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import quote

LIMIT = 25 * 1024 * 1024

def metadata(kind, path):
    if not 0 < path.stat().st_size <= LIMIT:
        raise ValueError("Arquivo fora do limite gratuito por chave do Workers KV.")
    compressed = kind in {"eventos", "gwis"}
    raw = path.read_bytes()
    doc = json.loads(gzip.decompress(raw) if compressed else raw)
    if kind == "eventos":
        if not all(isinstance(doc.get(key),list) for key in ("anteriores","acrescentada","eventos")):
            raise ValueError("Quadro de eventos incompatível.")
        reference = int(doc["referencia"])
    elif kind == "ifs":
        forecasts = doc["quadros"]
        if len(forecasts) < 25 or any(
            a["hora"] >= b["hora"] for a, b in zip(forecasts, forecasts[1:])
        ):
            raise ValueError("Sequência de previsão IFS incompleta ou desordenada.")
        reference = int(doc["rodada"])
    elif kind == "gwis":
        if len(doc["previsao"]) < 3 or not doc["historico"] or not doc["grade"]["pesos"]:
            raise ValueError("Arquivo GWIS incompleto.")
        reference = int(datetime.fromisoformat(doc["referencia"]).replace(tzinfo=timezone.utc).timestamp())
    else:
        products = doc["produtos"]
        for product in ("observado","RF0"):
            if not any(value is not None for value in products[product]["valores"]):
                raise ValueError(f"Produto essencial vazio: {product}.")
        observed = datetime.fromisoformat(products["observado"]["validade"])
        reference = int(observed.replace(tzinfo=observed.tzinfo or timezone.utc).timestamp())
    return dict(sha256=sha256(raw).hexdigest(),referencia=reference,gzip=compressed)

def publish(kind,path,meta):
    account = os.environ["CLOUDFLARE_ACCOUNT_ID"]
    namespace = os.environ["KV_NAMESPACE_ID"]
    token = os.environ["CLOUDFLARE_API_TOKEN"]
    key = quote("homologacao:analises:"+kind,safe="")
    base = f"https://api.cloudflare.com/client/v4/accounts/{account}/storage/kv/namespaces/{namespace}"
    curl = ["curl","--silent","--show-error","--max-time","90","--config","-"]
    auth = f'header = "Authorization: Bearer {token}"\n'
    with TemporaryDirectory() as folder:
        target = Path(folder)/"response.json"
        status = subprocess.run([*curl,"--output",str(target),"--write-out","%{http_code}",
                                 f"{base}/metadata/{key}"],input=auth,text=True,stdout=subprocess.PIPE,check=True).stdout
        if status == "200":
            previous = json.loads(target.read_text(encoding="utf-8")).get("result")
            if previous and (previous.get("sha256")==meta["sha256"] or previous.get("referencia",0)>meta["referencia"]):
                print(f"{kind}: versão vigente preservada.")
                return
        elif status != "404":
            raise RuntimeError(f"Consulta KV retornou HTTP {status}.")
        subprocess.run([*curl,"--fail","--output",str(target),"--request","PUT",
                        "--form",f"value=@{path.resolve()};type=application/octet-stream",
                        "--form-string","metadata="+json.dumps(meta,separators=(",",":")),
                        f"{base}/values/{key}"],input=auth,text=True,check=True)
        if not json.loads(target.read_text(encoding="utf-8")).get("success"):
            raise RuntimeError("O Cloudflare não confirmou a publicação.")
        print(f"{kind}: publicado apenas na chave de homologação.")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tipo",choices=("eventos","inpe","ifs","gwis"))
    parser.add_argument("arquivo",type=Path)
    parser.add_argument("--publicar",action="store_true")
    args = parser.parse_args()
    info = metadata(args.tipo,args.arquivo)
    print(f"{args.tipo}: {args.arquivo.stat().st_size} bytes, referência {info['referencia']}.")
    if args.publicar:
        publish(args.tipo,args.arquivo,info)
