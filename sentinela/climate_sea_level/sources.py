"""Catalogo fixo das fontes do nivel do mar (allowlist: nenhum parametro externo entra em URL).

- CU SLRG (Nerem et al. 2018): GMSL por altimetria, sazonal removida, GIA aplicada (mm). O nome da release
  esta na URL (ex.: 2026_rel2); o pipeline descobre a release mais recente na pagina /data do CU e cai na
  ultima URL conhecida (com aviso) se a pagina mudar.
- CU "Total Sea Level Change" (mapa 0,5 grau, cm) da mesma release: so para o painel regional.
- PSMSL RLR mensal (Holgate et al. 2013): zip unico; so os 4 arquivos das estacoes escolhidas sao lidos.
- UHSLC Fast Delivery diario (Caldwell et al. 2015): Salvador (d708), agregado em meses com >= 20 dias.
- NGL MIDAS IGS20 (Blewitt et al. 2016): velocidade vertical do GNSS + serie tenv3 para o controle de qualidade.
"""

from __future__ import annotations

from dataclasses import dataclass

CU_HOST = "sealevel.colorado.edu"
CU_DATA_PAGE = "https://sealevel.colorado.edu/data"
CU_RELEASE_PAGE = "https://sealevel.colorado.edu/data/{slug}"
CU_MAP_PAGE = "https://sealevel.colorado.edu/data/total-sea-level-change"
CU_SERIES_URL = "https://sealevel.colorado.edu/files/{release}/gmsl_{compact}_seasons_rmvd.txt"
CU_MAP_URL = "https://sealevel.colorado.edu/files/Total%20Sea%20Level%20Change/cu_total_sea_level_change_{release}.nc"
CU_KNOWN_RELEASE = "2026_rel2"  # conferida em 14/12/2026 (arquivo de 21/08/2026)

PSMSL_ZIP_URL = "https://psmsl.org/data/obtaining/rlr.monthly.data/rlr_monthly.zip"
UHSLC_FD_URL = "https://uhslc.soest.hawaii.edu/data/csv/fast/daily/d{uhslc_id}.csv"
NGL_MIDAS_URL = "https://geodesy.unr.edu/gps_timeseries/IGS20/midas/midas.SA.txt"
NGL_TENV3_URL = "https://geodesy.unr.edu/gps_timeseries/IGS20/tenv3/IGS20/{site}.tenv3"

ALLOWED_HOSTS = frozenset({CU_HOST, "psmsl.org", "uhslc.soest.hawaii.edu", "geodesy.unr.edu"})

CU_KEY = "CU_GMSL"
PSMSL_KEY = "PSMSL_RLR"
UHSLC_KEY = "UHSLC_FD"
GLOBAL_STATION = "global"
NGL_SOLUTION = "NGL_MIDAS_IGS20"


@dataclass(frozen=True)
class Gauge:
    key: str
    name: str
    lat: float
    lon: float
    psmsl_id: int
    uhslc_fd_id: int | None  # so Salvador tem Fast Delivery ativo


# Coordenadas do filelist.txt do PSMSL (23/11/2026).
GAUGES: dict[str, Gauge] = {
    "salvador": Gauge("salvador", "Salvador (BA)", -12.966667, -38.516667, 578, 708),
    "canavieiras": Gauge("canavieiras", "Canavieiras (BA)", -15.666667, -38.966667, 699, None),
    "cananeia": Gauge("cananeia", "Cananeia (SP)", -25.016667, -47.933333, 726, None),
    "ilha_fiscal": Gauge("ilha_fiscal", "Ilha Fiscal (RJ)", -22.896667, -43.166667, 1032, None),
}

# Estacoes GNSS avaliadas (NGL MIDAS IGS20). Cada uma e avaliada para o maregrafo indicado; a correcao do
# terreno so e aplicada com a estacao aprovada mais proxima (<= GNSS_MAX_DISTANCE_KM). BATF (Teixeira de
# Freitas) nao tem maregrafo no raio: fica como referencia do criterio de reprovacao perto de Abrolhos.
# Canavieiras (1952-1963) e anterior ao GNSS: nenhuma estacao e avaliada.
GNSS_CANDIDATES: dict[str, str | None] = {
    "SSA1": "salvador",
    "SAVO": "salvador",
    "NEIA": "cananeia",
    "ONRJ": "ilha_fiscal",
    "RJNI": "ilha_fiscal",
    "RIOD": "ilha_fiscal",
    "BATF": None,
}


def psmsl_member(psmsl_id: int) -> str:
    return f"rlr_monthly/data/{psmsl_id}.rlrdata"


def uhslc_fd_url(uhslc_id: int) -> str:
    return UHSLC_FD_URL.format(uhslc_id=uhslc_id)


def tenv3_url(site: str) -> str:
    return NGL_TENV3_URL.format(site=site)


def cu_series_url(release: str) -> str:
    return CU_SERIES_URL.format(release=release, compact=release.replace("_", ""))


def cu_map_url(release: str) -> str:
    return CU_MAP_URL.format(release=release)


def psmsl_segment(psmsl_id: int) -> str:
    return f"psmsl_rlr_{psmsl_id}"


def uhslc_segment(uhslc_id: int) -> str:
    return f"uhslc_fd_d{uhslc_id}"


CU_SEGMENT = "cu_gmsl"
