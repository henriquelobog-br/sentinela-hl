"""Agregado da FAO versionado no repositorio (fonte padrao quando a FAO ao vivo nao responde).

Mesma licao do GRIIDC (Fase Zonas mortas): sites atras de CDN podem responder HTTP 403 aos runners do
GitHub Actions. O zip completo (5,8 MB) nao entra no repositorio; entra so o agregado derivado dele
(CC BY 4.0 permite adaptar e redistribuir com atribuicao), com a proveniencia: edicao, URL, sha256 e
tamanho do zip de origem e sha256 de cada CSV. Qualquer divergencia falha alto (nada e gravado).

Regenerar (fora do Actions, depois de baixar o zip e conferir):
  python -m sentinela.climate_fisheries.vendored caminho/Capture_AAAA.N.N.zip AAAA.N.N
"""

from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .parse import Aggregate, FisheriesContractError, aggregate_zip, read_aggregate, write_aggregate
from .sources import (
    FAO_LICENSE,
    FAO_TERMS_URL,
    PINNED_RELEASE,
    PINNED_ZIP_SHA256,
    PINNED_ZIP_SIZE,
    release_key,
    release_url,
)

DATA_DIR = Path(__file__).resolve().parent / "data"


def attribution(release: str, first: int, last: int, accessed: date) -> str:
    """Formato exigido pelos termos da FAO (item 3, Attribution)."""
    return (f"FAO. {release_key(release)[0]}. FishStat: Global capture production {first}-{last}. "
            f"Accessed on {accessed.day} {accessed.strftime('%B')} {accessed.year}. "
            f"{release_url(release)} Licence: CC-BY-4.0.")


@dataclass(frozen=True)
class Vendored:
    aggregate: Aggregate
    release: str
    zip_sha256: str
    zip_size: int


def vendored_dir(release: str = PINNED_RELEASE) -> Path:
    release_key(release)
    return DATA_DIR / f"fao_capture_{release}"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_vendored(directory: Path | None = None) -> Vendored:
    """Le o agregado versionado e confere edicao/sha256 do zip (pino do codigo) e sha256 dos CSVs."""
    directory = directory or vendored_dir()
    try:
        meta = json.loads((directory / "PROVENIENCIA.json").read_text(encoding="utf-8"))
        areas_raw = (directory / "marine_area_year.csv").read_bytes()
        countries_raw = (directory / "marine_country_latest.csv").read_bytes()
    except OSError as exc:
        raise FisheriesContractError(f"agregado FAO versionado ilegivel ({type(exc).__name__})") from None
    except json.JSONDecodeError:
        raise FisheriesContractError("proveniencia do agregado FAO nao e JSON") from None
    if (meta.get("release") != PINNED_RELEASE or meta.get("zip_sha256") != PINNED_ZIP_SHA256
            or meta.get("zip_size_bytes") != PINNED_ZIP_SIZE):
        raise FisheriesContractError("proveniencia do agregado FAO diferente do pino do codigo")
    if meta.get("license") != FAO_LICENSE or meta.get("zip_url") != release_url(PINNED_RELEASE):
        raise FisheriesContractError("proveniencia do agregado FAO: licenca ou URL inesperada")
    files = meta.get("files") or {}
    if (files.get("marine_area_year.csv") != hashlib.sha256(areas_raw).hexdigest()
            or files.get("marine_country_latest.csv") != hashlib.sha256(countries_raw).hexdigest()):
        raise FisheriesContractError("agregado FAO versionado alterado (sha256 dos CSVs nao confere)")
    agg = read_aggregate(areas_raw.decode("utf-8"), countries_raw.decode("utf-8"))
    return Vendored(agg, PINNED_RELEASE, PINNED_ZIP_SHA256, PINNED_ZIP_SIZE)


def build_vendored(zip_path: Path, release: str, downloaded_at: date) -> Path:
    body = zip_path.read_bytes()
    agg = aggregate_zip(body)
    out = vendored_dir(release)
    paths = write_aggregate(agg, out)
    meta = {
        "dataset": "FAO FishStat - Global capture production (Capture_Quantity.csv)",
        "release": release,
        "zip_url": release_url(release),
        "zip_size_bytes": len(body),
        "zip_sha256": hashlib.sha256(body).hexdigest(),
        "downloaded_at": downloaded_at.isoformat(),
        "license": FAO_LICENSE,
        "terms_url": FAO_TERMS_URL,
        "attribution": attribution(release, agg.first_year, agg.last_year, downloaded_at),
        "filter": ("MEASURE=Q_tlw; Yearbook_Group_En='Aquatic animals (Fish, crustaceans and molluscs, etc.)'; "
                   "AREA.CODE in 18,21,27,31,34,37,41,47,48,51,57,58,61,67,71,77,81,87,88"),
        "columns": ("catch_t = soma de VALUE (toneladas, peso vivo); imputed_t = parte com STATUS 'I' "
                    "(imputado pela FAO); estimated_t = parte com STATUS 'E' (estimado pelo pais)"),
        "years": [agg.first_year, agg.last_year],
        "country_year": agg.last_year,
        "files": {p.name: _sha(p) for p in paths.values()},
    }
    (out / "PROVENIENCIA.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


if __name__ == "__main__":  # pragma: no cover - ferramenta manual
    print(build_vendored(Path(sys.argv[1]), sys.argv[2], date.today()))
