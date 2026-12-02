"""Empacota as bases fixas do gerador para armazenamento privado."""
import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bases", type=Path)
    parser.add_argument("destino", type=Path)
    args = parser.parse_args()
    paths = (
        "homologacao-assets/camadas.js",
        "homologacao-assets/territorial/rodovias.geojson",
        "territorial-fontes/recorte.geojson",
        "setores-boletins.kml",
    )
    candidate = args.destino.with_suffix(".part")
    try:
        with ZipFile(candidate, "w", ZIP_DEFLATED) as bundle:
            for path in paths:
                bundle.write(args.bases / path, path)
        if candidate.stat().st_size > 25 * 1024 * 1024:
            raise ValueError("Os insumos excedem o limite por chave do Workers KV.")
        candidate.replace(args.destino)
    finally:
        candidate.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
