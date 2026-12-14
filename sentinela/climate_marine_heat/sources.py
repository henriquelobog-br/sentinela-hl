"""Catalogo fixo das fontes de ondas de calor marinhas e branqueamento (allowlist: nada externo entra em URL).

- NOAA Coral Reef Watch (CRW) v3.1, Estacoes Virtuais 5 km (Skirving et al. 2020; NOAA CRW 2018,
  doi:10.25921/6jgr-pt28): arquivo ASCII diario por estacao, de 1985-01-01 ate ontem (DHW e BAA calculados pela NOAA
  a partir do HotSpot no percentil 90 dos pixels de recife do poligono).
- CRW 5 km global diario (mesmo produto): BAA de 8 categorias ("baa5", 0-7) para a estatistica global e DHW para o
  mapa regional. Arquivos de 0,6-0,9 MB (BAA) e ~4,9 MB (DHW) por dia; BAA diario existe desde 1985-03-25.
- Mascara oficial de recifes do CRW: variavel reef_mask do produto Thermal History v3.5 (ReefBase, Millennium Maps,
  Reefs at Risk-Revisited e outros registros documentados), sem login. Arquivo de 140 MB, fixado por sha256.
- NOAA OISST v2.1 (Huang et al. 2021) via THREDDS/NCSS da NOAA PSL: recorte diario 21-12 S, 41-35 W, 0,25 grau.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

VS_HOST = "coralreefwatch.noaa.gov"
CRW_HOST = "www.star.nesdis.noaa.gov"
PSL_HOST = "psl.noaa.gov"
ALLOWED_HOSTS = frozenset({VS_HOST, CRW_HOST, PSL_HOST})

VS_URL = "https://coralreefwatch.noaa.gov/product/vs/data/{slug}.txt"
CRW_DAILY_URL = (
    "https://www.star.nesdis.noaa.gov/pub/sod/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/"
    "{product}/{year:04d}/ct5km_{product}_v3.1_{ymd}.nc"
)
REEF_MASK_URL = (
    "https://www.star.nesdis.noaa.gov/pub/socd/mecb/crw/data/thermal_history/v3.5/"
    "noaa_crw_thermal_history_sst_trend_v3.5.nc"
)
# Conferido em 14/12/2026: 140.222.953 bytes; 57.504 pixels de recife (reef_mask == 1) entre 35,2 S e 34,1 N.
REEF_MASK_SHA256 = "f56c3c21cbd7289ab0585ac81bc5f8d3bad1588f68cc56ed1a53c6c2717a0ce3"
REEF_MASK_PIXELS = 57504

OISST_URL = (
    "https://psl.noaa.gov/thredds/ncss/grid/Datasets/noaa.oisst.v2.highres/sst.day.mean.{year}.nc"
    "?var=sst&north=-12&south=-21&west=319&east=325&horizStride=1"
    "&time_start={year}-01-01T00:00:00Z&time_end={year}-12-31T00:00:00Z&accept=netcdf"
)
OISST_FIRST_YEAR = 1982

BAA_PRODUCT = "baa5"
DHW_PRODUCT = "dhw"
BAA_FIRST_DATE = date(1985, 3, 25)  # primeiro arquivo diario baa5 (listagem do diretorio 1985, conferida 14/12/2026)

VS_KEY = "CRW_VS"
OISST_KEY = "OISST_V21"
BAA_KEY = "CRW_BAA5"
DHW_KEY = "CRW_DHW"

# Hobday et al. (2016), doi:10.1016/j.pocean.2015.12.014; categorias de Hobday et al. (2018), doi:10.5670/oceanog.2018.205.
MHW_BASELINE = (1983, 2012)

# Categorias do BAA de 8 niveis (comentario do proprio arquivo baa5).
BAA_LABELS = {
    0: "Sem estresse",
    1: "Vigilancia",
    2: "Aviso",
    3: "Alerta 1",
    4: "Alerta 2",
    5: "Alerta 3",
    6: "Alerta 4",
    7: "Alerta 5",
}
ALERT1 = 3


@dataclass(frozen=True)
class Station:
    key: str
    slug: str
    header_name: str
    label: str
    lat_min: float
    lat_max: float
    lon_min: float
    lon_max: float


# Caixas envolventes dos poligonos oficiais das estacoes (vs_polygons.json do CRW, baixado em 14/12/2026).
STATIONS: dict[str, Station] = {
    s.key: s
    for s in (
        Station("abrolhos", "abrolhos_reefs", "Abrolhos Reefs, Brazil", "Abrolhos (BA)", -18.55, -15.9, -39.9, -38.25),
        Station("todos_os_santos", "todos_os_santos", "Todos os Santos, Brazil", "Baia de Todos os Santos (BA)",
                -14.35, -12.35, -39.2, -37.75),
        Station("costa_dos_corais", "costa_dos_corais", "Costa dos Corais, Brazil", "Costa dos Corais (AL/PE)",
                -10.55, -7.9, -36.5, -34.65),
        Station("maracajau", "maracajau", "Maracajau, Brazil", "Maracajau (RN)", -7.35, -4.85, -35.7, -34.55),
        Station("fernando_de_noronha", "fernando_de_noronha", "Fernando de Noronha, Brazil", "Fernando de Noronha (PE)",
                -4.15, -3.6, -34.05, -32.15),
        Station("buzios", "buzios", "Buzios, Brazil", "Buzios (RJ)", -23.2, -22.2, -42.15, -41.45),
        # "Trinadade": grafia do cabecalho e do arquivo da propria NOAA.
        Station("trindade", "trinadade_martim_vaz", "Trinadade and Martim Vaz, Brazil", "Trindade e Martim Vaz (ES)",
                -20.75, -20.2, -29.6, -28.65),
    )
}
DEFAULT_STATION = "abrolhos"


@dataclass(frozen=True)
class Box:
    key: str
    label: str
    lat_min: float
    lat_max: float
    lon_min: float  # 0-360, como no OISST
    lon_max: float


BOXES: dict[str, Box] = {
    "abrolhos": Box("abrolhos", "Banco dos Abrolhos (19,8-15,8 S; 40-37 W)", -19.8, -15.8, 320.0, 323.0),
    "costa_sul_ba": Box("costa_sul_ba", "Costa sul da Bahia (19,8-15,8 S; 39,5-38 W)", -19.8, -15.8, 320.5, 322.0),
}

# Mapa regional estatico de DHW: 0,25 grau (blocos de 5x5 pixels do CRW) sobre a costa e as ilhas do Brasil.
MAP_LAT = (-26.0, 0.0)
MAP_LON = (-50.0, -28.0)
MAP_CELL_DEG = 0.25


def vs_url(station: Station) -> str:
    return VS_URL.format(slug=station.slug)


def crw_daily_url(product: str, day: date) -> str:
    if product not in (BAA_PRODUCT, DHW_PRODUCT):
        raise ValueError(f"produto CRW fora do catalogo: {product}")
    return CRW_DAILY_URL.format(product=product, year=day.year, ymd=day.strftime("%Y%m%d"))


def oisst_url(year: int) -> str:
    if not OISST_FIRST_YEAR <= year <= 2100:
        raise ValueError(f"ano OISST fora do intervalo: {year}")
    return OISST_URL.format(year=year)
