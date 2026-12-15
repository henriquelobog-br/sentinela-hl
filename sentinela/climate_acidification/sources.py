"""Catalogo fixo das fontes de acidificacao (allowlist: nenhum parametro externo entra em URL).

- HOT (Dore et al. 2009): produto oficial de superficie da Station ALOHA (media 0-30 dbar por cruzeiro), com
  pH e pCO2 calculados de DIC e TA pelo proprio grupo (CO2SYS, Mehrbach refit Dickson & Millero 1987,
  boro de Uppstrom 1974, escala total, 10 dbar). Faltantes = -999. Conferido em 15/12/2026: 355 cruzeiros,
  31/10/1988 a 20/12/2024, "Last updated 1 January 2026".
- BATS (BCO-DMO 3782, CC-BY-4.0): garrafas discretas; so DIC e alcalinidade (sem pH/pCO2), entao o pH e o
  pCO2 sao DERIVADOS aqui com PyCO2SYS nas mesmas opcoes do HOT. A versao vigente vem da API do BCO-DMO e o
  ERDDAP e lido pelo identificador VERSIONADO (o identificador sem versao aponta para uma copia de 2016).
  Flags oficiais (pagina do dataset 3782): 1 = unverified, 2 = verified acceptable, 3 = questionable,
  4 = bad, 9 = no data; QF_bottle: -3 = suspect, 1 = unverified, 2 = verified/acceptable. Regra conservadora:
  so entra garrafa com flag 2 em garrafa, profundidade, temperatura, DIC e alcalinidade.
- Mauna Loa (NOAA GML): media mensal de CO2 atmosferico (ppm, fracao molar em ar seco).
"""

from __future__ import annotations

HOT_URL = "https://hahana.soest.hawaii.edu/hot/hotco2/HOT_surface_CO2.txt"
BATS_DATASET_ID = 3782
BATS_API_URL = "https://www.bco-dmo.org/api/dataset/3782"
BATS_ERDDAP_BASE = "https://erddap.bco-dmo.org/erddap"
MLO_URL = "https://gml.noaa.gov/webdata/ccgg/trends/co2/co2_mm_mlo.csv"

ALLOWED_HOSTS = frozenset({"hahana.soest.hawaii.edu", "www.bco-dmo.org", "erddap.bco-dmo.org", "gml.noaa.gov"})

HOT_KEY = "HOT_ALOHA"
BATS_KEY = "BATS"
MLO_KEY = "NOAA_GML_MLO"
STATIONS = (HOT_KEY, BATS_KEY)

HOT_LAYER = "0-30dbar"
BATS_LAYER = "0-10m"
BATS_MAX_DEPTH_M = 10.0
HOT_PRESSURE_DBAR = 10.0  # pressao assumida pelo HOT nos calculos in situ (readme)

HOT_METHOD = "Dore et al. 2009"
BATS_METHOD = "Bates et al. 2014; BCO-DMO 3782"
ORIGIN_PUBLISHED = "published_calc_dic_ta"
ORIGIN_DERIVED = "derived_pyco2sys"

# Opcoes do PyCO2SYS que reproduzem o pHcalc_insitu publicado do HOT (|dpH| <= 0,0001 nos 346 cruzeiros).
PYCO2SYS_VERSION = "1.8.3.4"
CARBONATE_OPTIONS = {"opt_pH_scale": 1, "opt_k_carbonic": 4, "opt_k_bisulfate": 1, "opt_total_borate": 1}
# Nutrientes supletivos quando faltam (os mesmos que o HOT usa: readme do produto).
DEFAULT_PHOSPHATE = 0.07
DEFAULT_SILICATE = 1.04

BATS_VARIABLES = (
    "time", "Cruise_num", "Cruise_type", "depth", "QF_Depth", "QF_bottle", "Temperature", "QF_Temp",
    "Salinity", "QF_Salinity", "CTD_Salinity", "QF_CTD_Sal", "CO2", "QF_DIC", "Alkalinity", "QF_Alk",
    "PO4", "QF_PO4", "Silicate", "QF_Silicate",
)
BATS_CRUISE_KINDS = {"BATS Core": "bats_core", "Bloom A": "bats_bloom_a", "Bloom B": "bats_bloom_b"}
BATS_GOOD_FLAG = "2"


def bats_erddap_id(version: int) -> str:
    if not isinstance(version, int) or isinstance(version, bool) or not 1 <= version <= 999:
        raise ValueError("versao do BATS invalida")
    return f"bcodmo_dataset_{BATS_DATASET_ID}_v{version}"


def bats_info_url(version: int) -> str:
    return f"{BATS_ERDDAP_BASE}/info/{bats_erddap_id(version)}/index.csv"


def bats_data_url(version: int) -> str:
    """CSV filtrado no servidor: so as colunas usadas, profundidade <= 10 m e DIC presente."""
    cols = ",".join(BATS_VARIABLES)
    return f"{BATS_ERDDAP_BASE}/tabledap/{bats_erddap_id(version)}.csv?{cols}&depth%3C=10&CO2!=NaN"


def bats_doi(version: int) -> str:
    return f"10.26008/1912/bco-dmo.{BATS_DATASET_ID}.{version}"
