"""Catalogo fixo das fontes da Fase Pesca global (allowlist: nenhum parametro externo entra em URL).

Captura: FAO FishStat "Global capture production", arquivo Capture_AAAA.N.N.zip em
https://www.fao.org/fishery/static/Data/ (indice de diretorio do Apache, com uma edicao por ano).
Licenca (conferida em 15/12/2026 em https://www.fao.org/contact-us/terms/db-terms-of-use/en e no
ReadMe.txt do zip): CC BY 4.0 complementada pelos termos de uso das bases estatisticas da FAO
(sem sugerir endosso, sem deturpar, atribuicao no formato da FAO).

Recorte: so captura MARINHA (19 areas principais da FAO, 18 a 88) de animais aquaticos (grupo do
Anuario "Aquatic animals (Fish, crustaceans and molluscs, etc.)"), em toneladas de peso vivo
(MEASURE = Q_tlw). Ficam fora: algas, mamiferos/repteis contados em unidades, perolas, corais,
esponjas e toda a pesca continental (areas 01-08). Aquicultura e outro arquivo e nao entra.

Agrupamento por oceano (decisao do Henrique, 15/12/2026). A FAO (coluna Ocean_Group_En) junta o
Artico (18) e o Mediterraneo/Mar Negro (37) ao "Atlantic Ocean and adjacent seas"; aqui o 37 fica
separado e o 18 (Artico, < 0,03 Mt/ano) continua no Atlantico, como na FAO.

Estoques: valores publicados nos textos da SOFIA (FAO), transcritos a mao em
data/fao_stock_status.csv com URL e trecho literal; nunca raspados.
"""

from __future__ import annotations

import re

FAO_HOST = "www.fao.org"
FAO_INDEX_URL = "https://www.fao.org/fishery/static/Data/"
FAO_LICENSE = "CC-BY-4.0"
FAO_TERMS_URL = "https://www.fao.org/contact-us/terms/db-terms-of-use/en"
RELEASE_RE = re.compile(r"Capture_(\d{4})\.(\d{1,2})\.(\d{1,2})\.zip")

# Edicao versionada no repositorio (data/fao_capture_<edicao>/); baixada em 15/12/2026.
PINNED_RELEASE = "2026.1.0"
PINNED_ZIP_SHA256 = "f2f87586fedbd571d717bcd790b97bd36064cebda4eabac4a00fdd6d3b96f6e4"
PINNED_ZIP_SIZE = 5762079

AQUATIC_ANIMALS = "Aquatic animals (Fish, crustaceans and molluscs, etc.)"
MEASURE_TONNES = "Q_tlw"
STATUS_IMPUTED = "I"  # "Value imputed by a receiving agency" (FAO)
STATUS_ESTIMATED = "E"  # "Estimated value" (pelo pais)

OCEAN_AREAS: dict[str, tuple[str, ...]] = {
    "ATLANTIC": ("18", "21", "27", "31", "34", "41", "47"),
    "MED_BLACK_SEA": ("37",),
    "INDIAN": ("51", "57"),
    "PACIFIC": ("61", "67", "71", "77", "81", "87"),
    "SOUTHERN": ("48", "58", "88"),
}
WORLD = "WORLD"
SERIES_KEYS = (WORLD, *OCEAN_AREAS)
MARINE_AREAS = frozenset(a for areas in OCEAN_AREAS.values() for a in areas)
INLAND_AREAS = frozenset({"01", "02", "03", "04", "05", "06", "07", "08"})
# 98/99 existem na tabela de codigos como marinhas, mas nao tem captura de animais (2026.1.0).
OTHER_MARINE_CODES = frozenset({"98", "99"})
AREA_TO_SERIES = {a: k for k, areas in OCEAN_AREAS.items() for a in areas}
# Ordem estavel das 19 areas marinhas (mapa por area; tabela da 060).
AREA_CODES = tuple(sorted(MARINE_AREAS))

FIRST_YEAR = 1950
TOP_N = 10
MAX_WORLD_T = 200_000_000

ALLOWED_HOSTS = frozenset({FAO_HOST})


def release_key(release: str) -> tuple[int, int, int]:
    m = re.fullmatch(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", release or "")
    if not m:
        raise ValueError(f"edicao FAO invalida: {release!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def release_url(release: str) -> str:
    release_key(release)
    return f"{FAO_INDEX_URL}Capture_{release}.zip"
