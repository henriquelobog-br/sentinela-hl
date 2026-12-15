"""Catalogo fixo das fontes da Fase Atlantico (allowlist: nenhum parametro externo entra em URL).

- RAPID-MOCHA-WBTS (26,5N): AMOC mensal = maximo da funcao de corrente em profundidade (Sv, positivo = norte) e
  componentes (Corrente da Florida, Ekman, upper mid-ocean). Versao v2024-2 publicada em 14/10/2026
  (DOI 10.5285/5c39bf4e-5140-5546-e063-7086abc027bc): 248 meses, 15/04/2004 a 15/11/2024. O nome do arquivo
  traz a versao; a versao vigente e descoberta na pagina de download (fallback: KNOWN_VERSION, com aviso).
  Cada versao nova recalcula a serie inteira -> trava de rebase (pipeline.guard_rapid).
- NOAA PSL TNA/TSA: anomalia mensal de TSM (HadISST1.1, base 1991-2020, SEM remocao de tendencia), 1948-01 em
  diante. Os arquivos *.long.data usam base 1951-2000 e estao parados: nunca usar.
"""

from __future__ import annotations

import re

RAPID_HOST = "rapid.ac.uk"
RAPID_DOWNLOAD_PAGE = "https://rapid.ac.uk/data/data-download"
RAPID_FILE_BASE = "https://rapid.ac.uk/sites/default/files/rapid_data/data/"
RAPID_KNOWN_VERSION = "v2024-2"  # conferida em 15/12/2026 (arquivos de 15/10/2026)
RAPID_VERSION_RE = re.compile(r"^v[0-9]{4}[.-][0-9a-z]{1,8}$")
RAPID_DOI_RE = re.compile(r"^10\.5285/[0-9a-f-]{36}$")
RAPID_KEY = "RAPID_26N"
RAPID_FIRST_MONTH = "2004-04-01"

PSL_HOST = "psl.noaa.gov"
TNA_URL = "https://psl.noaa.gov/data/correlation/tna.data"
TSA_URL = "https://psl.noaa.gov/data/correlation/tsa.data"
TNA_KEY = "PSL_TNA"
TSA_KEY = "PSL_TSA"
SST_URLS = {TNA_KEY: TNA_URL, TSA_KEY: TSA_URL}
SST_LABELS = {TNA_KEY: "TNAa", TSA_KEY: "TSAa"}
SST_PRODUCT = "HadISST1.1"
BASE_PERIOD = "1991-2020"
BASE_YEARS = (1991, 2020)
PSL_FIRST_YEAR = 1948

ALLOWED_HOSTS = frozenset({RAPID_HOST, PSL_HOST})


def check_version(version: str) -> str:
    if not isinstance(version, str) or not RAPID_VERSION_RE.match(version):
        raise ValueError("versao do RAPID invalida")
    return version


def rapid_transports_url(version: str) -> str:
    return f"{RAPID_FILE_BASE}RAPID_transports_{check_version(version)}.nc"


def rapid_layers_url(version: str) -> str:
    return f"{RAPID_FILE_BASE}RAPID_layers_{check_version(version)}.nc"


def version_sort_key(version: str) -> tuple[int, str]:
    check_version(version)
    return (int(version[1:5]), version[6:])
