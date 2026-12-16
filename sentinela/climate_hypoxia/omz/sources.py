"""Fontes do mapa de zonas de minimo de oxigenio (OMZ) e da base com relevo.

Execucao MANUAL (o WOA e atualizado raramente, a cada ~5 anos). Nenhum workflow agendado.
"""

from __future__ import annotations

WOA_URL = (
    "https://www.ncei.noaa.gov/data/oceans/woa/WOA23/DATA/oxygen/netcdf/all/1.00/"
    "woa23_all_o00_01.nc"
)
WOA_FILE_NAME = "woa23_all_o00_01.nc"
WOA_SHA256 = "92cc347022a1945fa3a8f8118259986ba6b7d48a063eb0bb31ae965862c17221"
WOA_SIZE = 74_838_932
WOA_PRODUCT = "World Ocean Atlas 2023, oxigenio dissolvido, climatologia anual 'all', grade 1 grau"
WOA_VERSION = "1.1 (30/05/2024)"
WOA_PERIOD = "1965-2022"
WOA_CITATION = (
    "Garcia, H.E., Z. Wang, C. Bouchard, S.L. Cross, C.R. Paver, J.R. Reagan, T.P. Boyer, "
    "R.A. Locarnini, A.V. Mishonov, O.K. Baranova, D. Seidov, D. Dukhovskoy (2024). "
    "World Ocean Atlas 2023, Volume 3: Dissolved Oxygen, Apparent Oxygen Utilization, and "
    "Dissolved Oxygen Saturation. A. Mishonov Technical Ed., NOAA Atlas NESDIS 91."
)
WOA_DOI = "10.25923/rb67-ns53"
WOA_LICENSE = "CC0 1.0 (catalogo data.gov, NCEI Accession 0270533); dominio publico nos EUA"
WOA_LICENSE_URL = "https://creativecommons.org/publicdomain/zero/1.0/"

NE_URL = "https://naciscdn.org/naturalearth/50m/raster/HYP_50M_SR_W.zip"
NE_FILE_NAME = "HYP_50M_SR_W.zip"
NE_SHA256 = "57d89405e8f7d1e5d1cca11701d394b3d45aea75b301a6992ad5571eff64527a"
NE_TIF_NAME = "HYP_50M_SR_W.tif"
NE_PRODUCT = (
    "Natural Earth 1:50m, Cross Blended Hypso with Shaded Relief and Water (HYP_50M_SR_W), v2.0.0"
)
NE_LICENSE = "dominio publico (Natural Earth terms of use)"
NE_LICENSE_URL = "https://www.naturalearthdata.com/about/terms-of-use/"

# Definicao aprovada: menor O2 entre 0 e 1000 m; classes < 20, 20 a < 60, >= 60 umol/kg.
DEPTH_MAX_M = 1000.0
THRESHOLD_SUBOXIC = 20.0
THRESHOLD_HYPOXIC = 60.0

# Web Mercator do Leaflet/OSM: latitude maxima.
MERCATOR_MAX_LAT = 85.0511287798066
OVERLAY_SIZE = 1440
BASEMAP_SIZE = 1536

OVERLAY_NAME = "omz-overlay.png"
BASEMAP_NAME = "omz-basemap.webp"
METADATA_NAME = "omz-map.json"

# RGBA por classe (0 = terra/sem dado, transparente).
CLASS_COLORS = {
    0: (0, 0, 0, 0),
    1: (186, 220, 245, 120),
    2: (249, 115, 22, 220),
    3: (153, 27, 27, 235),
}
