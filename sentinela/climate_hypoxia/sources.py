"""Catalogo fixo das fontes da Fase Zonas mortas (allowlist: nenhum parametro externo entra em URL).

Golfo do Mexico, plataforma Louisiana-Texas: area de fundo com O2 dissolvido < 2 mg/L medida no cruzeiro
de meio de verao (LUMCON/LSU, N. Rabalais e R. E. Turner).

- 1985-2014: GRIIDC R4.x264.000:0032 "Bottom-water area of Louisiana-Texas continental shelf hypoxia
  1985-2014", doi 10.7266/N7GF0RKZ, licenca CC0 (conferida em 15/12/2026 no JSON-LD da pagina). Arquivo
  "R4.x264.000-0032_O2 area.xlsx" (km2). Desde 15/12/2026 o pipeline le a copia versionada no
  repositorio (o Cloudflare do GRIIDC responde HTTP 403 aos runners); a API publica so e consultada
  como checagem opcional.
- 2015 em diante: comunicados de imprensa da NOAA (obra do governo dos EUA; "Most of NOAA's information is
  in the public domain", https://oceanservice.noaa.gov/about/faq.html). O valor e transcrito a mao em
  data/gulf_noaa_releases.csv (uma linha por ano, com URL e trecho literal); noaa.gov recusa clientes
  automaticos (HTTP 403), entao o arquivo entra por PR revisado, nunca por raspagem.
- 1989 (nao mapeado) e 2016 (mapeamento de so metade da area, sem valor comparavel) ficam sem linha.
- Baltico (SMHI) e Chesapeake (VIMS) NAO entram: valores anuais so em grafico/PDF, sem termos verificados.
"""

from __future__ import annotations

SYSTEM_KEY = "GULF_LATEX_SHELF"
SQ_MI_TO_KM2 = 2.589988110336  # 1 milha quadrada internacional em km2 (definicao exata)

GRIIDC_HOST = "data.griidc.org"
GRIIDC_SUBMISSION = 18944  # dataset_submission do R4.x264.000:0032 (pagina: data-submission="18944")
GRIIDC_FILE_LIST_URL = f"https://{GRIIDC_HOST}/api/files_dataset_submission/{GRIIDC_SUBMISSION}"
GRIIDC_DOWNLOAD_BASE = f"https://{GRIIDC_HOST}/api/file/download/"
GRIIDC_FILE_NAME = "R4.x264.000-0032_O2 area.xlsx"
GRIIDC_KNOWN_FILE_ID = 908311  # conferido em 15/12/2026
GRIIDC_DATASET_URL = "https://data.griidc.org/data/R4.x264.000:0032"
GRIIDC_DOI = "10.7266/N7GF0RKZ"
GRIIDC_LICENSE = "CC0-1.0"
GRIIDC_FIRST_YEAR = 1985
GRIIDC_LAST_YEAR = 2014
# Copia versionada (data/griidc_R4.x264.000-0032/), baixada em 15/12/2026; igual a fixture dos testes.
GRIIDC_VENDORED_SHA256 = "688ff4fc9d8f945e48bc00f373d5ca74e9e1f20c2b131c617e367e5a1e7e424b"
GRIIDC_VENDORED_SIZE = 13465

NOAA_LICENSE = "US-Gov-PD"
NOAA_FIRST_YEAR = 2015
NOAA_URL_PREFIXES = ("https://www.noaa.gov/media-release/", "https://www.noaa.gov/news-release/")

YEARS_WITHOUT_VALUE = {1989: "nao mapeado", 2016: "mapeamento de so metade da area (sem valor comparavel)"}

ALLOWED_HOSTS = frozenset({GRIIDC_HOST})


def griidc_download_url(file_id: int) -> str:
    if not isinstance(file_id, int) or isinstance(file_id, bool) or not 0 < file_id < 10**9:
        raise ValueError("fileId do GRIIDC invalido")
    return f"{GRIIDC_DOWNLOAD_BASE}{file_id}"


def sq_mi_to_km2(value: float) -> int:
    """Conversao registrada por linha (km2_converted = true); arredonda ao km2 inteiro (mesma regra do check SQL)."""
    return int(round(value * SQ_MI_TO_KM2))
