"""Fontes do mapa de atividade de pesca aparente (Global Fishing Watch, conjunto estatico v3.0).

Execucao MANUAL: a GFW publica versoes estaticas raramente (a v3.0 e de 11/03/2025, cobre 2012-2024).
Nenhum workflow agendado, nenhum token, nada gravado no Supabase.
Decisao aprovada (Henrique, 15/12/2026): anos 2013-2024 (2012 fica de fora: cobertura AIS incompleta),
grade de 0,5 grau, so o total no mapa, participacao por tipo de arte no texto, paleta viridis logaritmica.
"""

from __future__ import annotations

ZENODO_RECORD = "14982712"
ZENODO_RECORD_URL = "https://zenodo.org/records/14982712"
DATASET_DOI = "10.5281/zenodo.14982712"
DATASET_TITLE = "Global AIS-based Apparent Fishing Effort Dataset"
DATASET_VERSION = "3.0 (11/03/2025)"
DATASET_CITATION = (
    "Global Fishing Watch. 2025. Global AIS-based Apparent Fishing Effort Dataset, Version 3.0. "
    "https://doi.org/10.5281/zenodo.14982712"
)
# Conferido em doi.org (CSL JSON) em 15/12/2026: Science 359(6378), 904-908, 23/02/2018.
PAPER_CITATION = (
    "Kroodsma, D. A. et al. (2018). Tracking the global footprint of fisheries. "
    "Science 359(6378), 904-908."
)
PAPER_DOI = "10.1126/science.aao5646"
LICENSE = "CC BY-NC 4.0 (uso nao comercial)"
LICENSE_URL = "https://creativecommons.org/licenses/by-nc/4.0/"
ATTRIBUTION = "Powered by Global Fishing Watch."
ATTRIBUTION_URL = "https://globalfishingwatch.org"
TERMS_URL = "https://globalfishingwatch.org/terms-of-use/"

FILE_URL_TEMPLATE = "https://zenodo.org/api/records/14982712/files/{name}/content"


def file_name(year: int) -> str:
    return f"fleet-monthly-csvs-10-v3-{year}.zip"


# Arquivos mensais por bandeira e arte, celulas de 0,1 grau. Tamanho e md5 publicados no Zenodo;
# sha256 calculado por nos sobre os arquivos baixados em 15/12/2026 (md5 conferido com o Zenodo).
FILES: dict[int, dict[str, object]] = {
    2013: {"bytes": 33_267_898, "md5": "0965d473e9bf06b5e0567f3efad658fe",
           "sha256": "9811bb01c5ac61e84120377ff0c4e33c12818db76258b307f97b1664f6347498"},
    2014: {"bytes": 38_460_107, "md5": "525c250e8a942db79a56afcbdb9dc922",
           "sha256": "95094fd9de169abf888e294174d4cc44e71804bd638d240961f17b8483756668"},
    2015: {"bytes": 49_389_788, "md5": "f64ce2f0098de84ae21bbd5b0e80d937",
           "sha256": "843469b832f3de02b60d4f484109797c66d07a91cf13d28d162013c0813c9d87"},
    2016: {"bytes": 66_881_980, "md5": "06c8d023793bb5633e4e27b4f6abcd62",
           "sha256": "ceac9a1d42c3202841dcd02a5735edeff3a9b799884c9e3a061edae52cdee118"},
    2017: {"bytes": 85_581_110, "md5": "bd9c22c65fc49f72f54e7eaa4849b833",
           "sha256": "7de7ec5c44176e9972d770aec8b140c4ed0ea896edc6c7826719089fa4892077"},
    2018: {"bytes": 102_723_246, "md5": "1d35b8f0d914546d0ee67ac50cfd8e47",
           "sha256": "a78bebb845b8e1223841390291ff25fab71d7d7d6a33a6de3a7f17045f5d222c"},
    2019: {"bytes": 107_359_675, "md5": "f5e9c75c6e14f33c43e1ce213e2b592d",
           "sha256": "1c5d108c524b47639eb2f90d6023187ddb65e7c36768f4147ab30316d8f4dc69"},
    2020: {"bytes": 115_885_742, "md5": "630844627e5814edc9a63a99ba67f087",
           "sha256": "7a9d0fb68e3a88a3dc593df2b54723d883d490f1bd91f65ca7553a34a9ddfeee"},
    2021: {"bytes": 119_371_566, "md5": "7815df77783ed7064bdf1fefe11320a6",
           "sha256": "88a47e93b01522bf4018d8352671e51abbf672a81cf38b5097c1e9f99638573d"},
    2022: {"bytes": 127_746_383, "md5": "ef02529bb34d0cc75c62b740dc63d04b",
           "sha256": "53587e3f7274c90d19a719aff4d79e48a8dda9f2d1586a7d38d2be6c0b1d5c49"},
    2023: {"bytes": 138_966_163, "md5": "c7ddb54e8cf0b89aa30a9fea588e6253",
           "sha256": "cd73064a66d85c48a6b3f73f997c90fa2d151a1ad3485991d1020183a29eccb0"},
    2024: {"bytes": 131_678_917, "md5": "872b8b44e8833b9dff637bc659f85584",
           "sha256": "f119fca58a792f35c9769e2dbc3f5eb2352042195ad30bca240c94bfc8efe668"},
}
YEARS = tuple(sorted(FILES))
PROVISIONAL_YEARS = (2024,)  # README-known-issues-v3: "Data from 2024 are provisional"

# User-Agent enviado ao Zenodo (o Zenodo ja respondeu 403 "unusual traffic" a pedidos sem cabecalho).
USER_AGENT = "Mozilla/5.0 (compatible; SentinelaHub-generator/1.0; +https://sentinela-hl.lovable.app)"

EXPECTED_COLUMNS = (
    "date", "year", "month", "cell_ll_lat", "cell_ll_lon", "flag", "geartype",
    "hours", "fishing_hours", "mmsi_present",
)

# Grupos de arte (geartype da GFW -> grupo exibido). "fishing" = arte nao identificada pela GFW.
GEAR_GROUPS: dict[str, str] = {
    "trawlers": "arrasto",
    "drifting_longlines": "espinhel_pelagico",
    "fixed_gear": "artes_fixas", "pots_and_traps": "artes_fixas", "set_longlines": "artes_fixas",
    "set_gillnets": "artes_fixas", "dredge_fishing": "artes_fixas",
    "seiners": "cerco", "purse_seines": "cerco", "tuna_purse_seines": "cerco",
    "other_purse_seines": "cerco", "other_seines": "cerco",
    "squid_jigger": "pota",
    "pole_and_line": "linha", "trollers": "linha",
    "fishing": "nao_identificada",
}
GROUP_ORDER = ("arrasto", "espinhel_pelagico", "artes_fixas", "cerco", "pota", "linha", "nao_identificada")
GROUP_LABELS = {
    "arrasto": "Arrasto",
    "espinhel_pelagico": "Espinhel pelágico (de deriva)",
    "artes_fixas": "Artes fixas (espinhel de fundo, emalhe, covos, draga)",
    "cerco": "Cerco",
    "pota": "Pota/lula (squid jigger)",
    "linha": "Linha e vara, corrico",
    "nao_identificada": "Arte não identificada pela GFW",
}

# Grade e classes (horas de pesca aparente por celula de 0,5 grau por ano; fixas para todos os anos).
GRID_DEG = 0.5
CLASS_LIMITS_H = (10.0, 100.0, 1_000.0, 10_000.0, 100_000.0)
CLASS_LABELS = ("< 10", "10–100", "100–1.000", "1.000–10.000", "10.000–100.000", "≥ 100.000")
# Viridis (6 cores). A menor classe fica quase transparente para nao cobrir o mapa-base;
# a segunda, translucida; as demais, fortes. 0 = sem pesca aparente (transparente).
CLASS_COLORS: dict[int, tuple[int, int, int, int]] = {
    0: (0, 0, 0, 0),
    1: (72, 40, 120, 45),
    2: (65, 68, 135, 130),
    3: (42, 120, 142, 200),
    4: (34, 168, 132, 225),
    5: (122, 209, 81, 240),
    6: (253, 231, 37, 250),
}

MERCATOR_MAX_LAT = 85.0511287798066
OVERLAY_SIZE = 1440
METADATA_NAME = "gfw-map.json"


def overlay_name(year: int) -> str:
    return f"gfw-{year}.png"
