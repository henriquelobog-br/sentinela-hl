"""Catalogo fixo das fontes de OHC (allowlist: nenhum parametro externo entra em URL).

NOAA NCEI (Levitus et al. 2012): anomalias em 10^22 J relativas a climatologia 1955-2006; colunas
YEAR WO WOse NH NHse SH SHse ("se" = erro-padrao estatistico). Bacias w/p/a/i; camadas 0-700 e 0-2000 m.
- 0-2000 anual: arquivo congelado 1955-2010 (3month/h22-X0-2000m.dat, "all months", 09/10/2020) costurado
  com o arquivo anual vivo 2005->hoje (yearly/h22-X0-2000m.dat).
- 0-700 anual: um arquivo vivo continuo 1955->hoje.
- trimestral: 3month/h22-X0-Zm{1-3,4-6,7-9,10-12}.dat (0-2000 desde 2005; 0-700 desde 1955).
JMA (Ishii et al. 2017): Mundo apenas, anual, "Deviation from 1955", E(0-2000) = IC 95 %.
"""

from __future__ import annotations

from dataclasses import dataclass

NCEI_BASE = "https://www.ncei.noaa.gov/data/oceans/woa/DATA_ANALYSIS/3M_HEAT_CONTENT/DATA/basin"
JMA_URL = "https://www.data.jma.go.jp/kaiyou/data/english/ohc/ohc_global_1955.txt"
ALLOWED_HOSTS = frozenset({"www.ncei.noaa.gov", "www.data.jma.go.jp"})

BASINS: dict[str, str] = {"world": "w", "pacific": "p", "atlantic": "a", "indian": "i"}
LAYERS: dict[str, str] = {"0-700": "700", "0-2000": "2000"}
QUARTER_FILES: dict[int, str] = {1: "1-3", 2: "4-6", 3: "7-9", 4: "10-12"}

NCEI_KEY = "NCEI_OHC"
JMA_KEY = "JMA_OHC"
NCEI_REFERENCE = "1955-2006"
JMA_REFERENCE = "1955"
NCEI_METHOD = "Levitus et al. 2012"
JMA_METHOD = "Ishii et al. 2017"

SEGMENT_FROZEN = "ncei_frozen_1955_2004"
SEGMENT_YEARLY = "ncei_yearly"
SEGMENT_QUARTER = "ncei_3month"
SEGMENT_JMA = "jma_annual"

# sha256 dos arquivos congelados 1955-2010 (0-2000 m), conferidos em 14/12/2026. Se mudar, o NCEI
# reprocessou o historico: a carga bloqueia ate revisao humana (--accept-rebase).
FROZEN_SHA256: dict[str, str] = {
    "world": "fcf299ac6bef8b32a1f03a2e8589107b3f3df58e08663b56a8c56115119e6065",
    "pacific": "43dd4fb542fa1ca8d4235487e2a65fc79c333bab8267eeae9ee5755ba00c74e0",
    "atlantic": "c257add7c679cadf99178d5f5314a75c7c13880238bb1e360bca341df1d6cb54",
    "indian": "8f2463b00e4a8a5ab46016929b6a47bd5e6bb5fc2a207c3dd1f50aa6b582b5cf",
}


@dataclass(frozen=True)
class NceiFiles:
    basin: str
    layer: str
    annual_url: str
    frozen_url: str | None
    quarter_urls: dict[int, str]


def ncei_files(basin: str, layer: str) -> NceiFiles:
    b, z = BASINS[basin], LAYERS[layer]
    annual = f"{NCEI_BASE}/yearly/h22-{b}0-{z}m.dat"
    frozen = f"{NCEI_BASE}/3month/h22-{b}0-{z}m.dat" if layer == "0-2000" else None
    quarters = {q: f"{NCEI_BASE}/3month/h22-{b}0-{z}m{suffix}.dat" for q, suffix in QUARTER_FILES.items()}
    return NceiFiles(basin, layer, annual, frozen, quarters)


def all_ncei_files() -> list[NceiFiles]:
    return [ncei_files(b, z) for b in BASINS for z in LAYERS]


def all_urls() -> list[str]:
    urls: list[str] = []
    for f in all_ncei_files():
        if f.frozen_url:
            urls.append(f.frozen_url)
        urls.append(f.annual_url)
        urls.extend(f.quarter_urls[q] for q in sorted(f.quarter_urls))
    urls.append(JMA_URL)
    return urls
