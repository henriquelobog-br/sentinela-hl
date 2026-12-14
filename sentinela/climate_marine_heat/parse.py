"""Leitura e validacao (contrato) das fontes: estacao virtual CRW, recorte OISST, BAA/DHW 5 km e mascara de recifes."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise

import netCDF4
import numpy as np

from .sources import BOXES, MAP_CELL_DEG, MAP_LAT, MAP_LON, REEF_MASK_PIXELS, Station

CRW_EPOCH = datetime(1981, 1, 1, tzinfo=UTC)
OISST_EPOCH = date(1800, 1, 1)
GRID_STEP = 0.05
GRID_LAT0 = 89.975  # primeira linha (norte) da grade global de 5 km do CRW
GRID_LON0 = -179.975
GRID_SHAPE = (3600, 7200)
BOX_PIXELS = {"abrolhos": 156, "costa_sul_ba": 84}  # pixels OISST de 0,25 grau com dado (conferido 14/12/2026)


class MarineHeatContractError(ValueError):
    """Arquivo fora do contrato esperado (formato, datas, faixas)."""


# ---------------------------------------------------------------- estacao virtual (ASCII)


@dataclass(frozen=True)
class VsRow:
    day: date
    sst_min: float
    sst_max: float
    sst_90hs: float
    ssta_90hs: float
    hs_90: float
    dhw: float | None  # None antes da primeira data valida de DHW
    baa: int | None  # None antes da primeira data valida de BAA


@dataclass
class VsFile:
    name: str
    center_lat: float
    center_lon: float
    mmm: float
    monthly: list[float]
    first_dhw: date
    first_baa: date
    rows: list[VsRow] = field(default_factory=list)
    missing_days: int = 0  # a NOAA tem lacunas pontuais (ex.: jan/2025 em 2 estacoes)


def _ydm(text: str) -> date:
    parts = text.split()
    if len(parts) != 3:
        raise MarineHeatContractError(f"data de validade fora do formato 'AAAA DD MM': {text!r}")
    y, d, m = (int(p) for p in parts)
    return date(y, m, d)


def _blocks(text: str) -> dict[str, str]:
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").split("\n")]
    out: dict[str, str] = {}
    i = 0
    while i < len(lines) and not lines[i].startswith("YYYY MM DD"):
        if lines[i].endswith(":") and i + 1 < len(lines):
            out[lines[i][:-1].strip()] = lines[i + 1].strip()
            i += 2
            continue
        i += 1
    if i >= len(lines):
        raise MarineHeatContractError("cabecalho de colunas 'YYYY MM DD ...' ausente")
    out["__columns__"] = lines[i]
    out["__start__"] = str(i + 1)
    return out


VS_COLUMNS = "YYYY MM DD SST_MIN SST_MAX SST@90th_HS SSTA@90th_HS 90th_HS>0 DHW_from_90th_HS>1 BAA_7day_max"


def parse_vs(text: str, station: Station) -> VsFile:
    head = _blocks(text)
    if head.get("Name") != station.header_name:
        raise MarineHeatContractError(f"estacao inesperada: {head.get('Name')!r} (esperado {station.header_name!r})")
    if " ".join(head["__columns__"].split()) != VS_COLUMNS:
        raise MarineHeatContractError("colunas da estacao virtual mudaram")
    try:
        lon = float(head["Polygon Middle Longitude"])
        lat = float(head["Polygon Middle Latitude"])
        mmm = float(head["Averaged Maximum Monthly Mean"])
        monthly = [float(v) for v in head["Averaged Monthly Mean (Jan-Dec)"].split()]
        first_dhw = _ydm(head["First Valid DHW Date"])
        first_baa = _ydm(head["First Valid BAA Date"])
    except (KeyError, ValueError) as exc:
        raise MarineHeatContractError(f"cabecalho da estacao incompleto: {exc}") from None
    if len(monthly) != 12 or not (15.0 <= mmm <= 33.0) or abs(max(monthly) - mmm) > 0.01:
        raise MarineHeatContractError("climatologia mensal/MMM fora do contrato")
    if not (station.lat_min <= lat <= station.lat_max and station.lon_min <= lon <= station.lon_max):
        raise MarineHeatContractError("centro do poligono fora da caixa conhecida da estacao")
    vs = VsFile(head["Name"], lat, lon, mmm, monthly, first_dhw, first_baa)
    previous: date | None = None
    for ln in text.replace("\r\n", "\n").split("\n")[int(head["__start__"]):]:
        if not ln.strip():
            continue
        parts = ln.split()
        if len(parts) != 10:
            raise MarineHeatContractError(f"linha com {len(parts)} colunas: {ln[:60]!r}")
        try:
            day = date(int(parts[0]), int(parts[1]), int(parts[2]))
            values = [float(v) for v in parts[3:9]]
            baa = int(parts[9])
        except ValueError:
            raise MarineHeatContractError(f"linha ilegivel: {ln[:60]!r}") from None
        if previous is not None and day <= previous:
            raise MarineHeatContractError(f"datas fora de ordem em {day} (anterior {previous})")
        if previous is not None and day != previous + timedelta(days=1):
            vs.missing_days += (day - previous).days - 1
        previous = day
        sst_min, sst_max, sst90, ssta90, hs90, dhw = values
        if not all(math.isfinite(v) for v in values):
            raise MarineHeatContractError(f"valor nao finito em {day}")
        if not (5.0 <= sst_min <= sst90 + 1e-6 and sst90 <= sst_max + 1e-6 and sst_max <= 36.0):
            raise MarineHeatContractError(f"SST fora da faixa/ordem em {day}")
        if not (-10.0 <= ssta90 <= 10.0 and 0.0 <= hs90 <= 10.0 and 0.0 <= dhw <= 60.0 and 0 <= baa <= 7):
            raise MarineHeatContractError(f"HS/DHW/BAA fora da faixa em {day}")
        vs.rows.append(
            VsRow(day, sst_min, sst_max, sst90, ssta90, hs90,
                  dhw if day >= first_dhw else None, baa if day >= first_baa else None)
        )
    if not vs.rows or vs.rows[0].day != date(1985, 1, 1):
        raise MarineHeatContractError("serie da estacao nao comeca em 1985-01-01")
    return vs


# ---------------------------------------------------------------- OISST (recorte NCSS)


def _dataset(body: bytes, what: str) -> netCDF4.Dataset:
    try:
        return netCDF4.Dataset("inmemory.nc", mode="r", memory=body)
    except OSError as exc:
        raise MarineHeatContractError(f"{what}: netCDF ilegivel ({exc})") from None


def oisst_box_means(body: bytes, year: int) -> dict[str, list[tuple[date, float]]]:
    """Media simples dos pixels validos de cada caixa, por dia (mesmo calculo do plano)."""
    ds = _dataset(body, f"OISST {year}")
    try:
        units = ds.variables["time"].units
        if units != "days since 1800-01-01 00:00:00":
            raise MarineHeatContractError(f"OISST {year}: unidade de tempo inesperada {units!r}")
        days = [OISST_EPOCH + timedelta(days=round(float(t))) for t in ds.variables["time"][:]]
        lat = np.asarray(ds.variables["lat"][:], dtype="f8")
        lon = np.asarray(ds.variables["lon"][:], dtype="f8")
        sst = np.ma.filled(ds.variables["sst"][:].astype("f8"), np.nan)
    finally:
        ds.close()
    if not days or any(d.year != year for d in days):
        raise MarineHeatContractError(f"OISST {year}: datas fora do ano pedido")
    if any((b - a).days != 1 for a, b in pairwise(days)):
        raise MarineHeatContractError(f"OISST {year}: lacuna de datas")
    if days[0] != date(year, 1, 1):
        raise MarineHeatContractError(f"OISST {year}: nao comeca em 1o de janeiro")
    sst[(sst < -3) | (sst > 45)] = np.nan
    out: dict[str, list[tuple[date, float]]] = {}
    for key, box in BOXES.items():
        li = (lat >= box.lat_min) & (lat <= box.lat_max)
        lj = (lon >= box.lon_min) & (lon <= box.lon_max)
        sub = sst[:, li][:, :, lj].reshape(len(days), -1)
        valid = (~np.isnan(sub)).sum(axis=1)
        if int(valid.max()) != BOX_PIXELS[key] or int(valid.min()) < BOX_PIXELS[key] * 0.9:
            raise MarineHeatContractError(f"OISST {year}: pixels validos na caixa {key} fora do esperado")
        means = np.nanmean(sub, axis=1)
        if not np.all((means > 15) & (means < 33)):
            raise MarineHeatContractError(f"OISST {year}: media da caixa {key} fora da faixa 15-33 C")
        out[key] = [(d, float(v)) for d, v in zip(days, means)]
    return out


# ---------------------------------------------------------------- CRW 5 km global


def _crw_day(ds: netCDF4.Dataset, what: str) -> date:
    var = ds.variables["time"]
    if var.units != "seconds since 1981-01-01 00:00:00" or var.shape != (1,):
        raise MarineHeatContractError(f"{what}: eixo de tempo inesperado")
    return (CRW_EPOCH + timedelta(seconds=int(var[0]))).date()


def _check_grid(ds: netCDF4.Dataset, what: str) -> None:
    lat = np.asarray(ds.variables["lat"][:], dtype="f8")
    lon = np.asarray(ds.variables["lon"][:], dtype="f8")
    if lat.shape != (GRID_SHAPE[0],) or lon.shape != (GRID_SHAPE[1],):
        raise MarineHeatContractError(f"{what}: grade diferente de 3600x7200")
    if abs(lat[0] - GRID_LAT0) > 1e-3 or abs(lon[0] - GRID_LON0) > 1e-3 or abs(lat[1] - lat[0] + GRID_STEP) > 1e-4:
        raise MarineHeatContractError(f"{what}: origem/passo da grade inesperados")


@dataclass(frozen=True)
class ReefMask:
    rows: np.ndarray  # indices na grade global (norte -> sul)
    cols: np.ndarray

    @property
    def n_reef(self) -> int:
        return int(self.rows.size)


def parse_reef_mask(body: bytes) -> ReefMask:
    """reef_mask (0/1) do Thermal History v3.5 -> indices na grade diaria de 5 km do CRW."""
    ds = _dataset(body, "mascara de recifes")
    try:
        var = ds.variables.get("reef_mask")
        if var is None or getattr(var, "flag_meanings", "") != "non-reef reef":
            raise MarineHeatContractError("mascara de recifes: variavel reef_mask ausente ou com outro significado")
        mask = np.ma.filled(var[:], 0)
        lat = np.round(np.asarray(ds.variables["lat"][:], dtype="f8"), 3)
        lon = np.round(np.asarray(ds.variables["lon"][:], dtype="f8"), 3)
    finally:
        ds.close()
    iy, ix = np.nonzero(mask == 1)
    if iy.size != REEF_MASK_PIXELS:
        raise MarineHeatContractError(f"mascara de recifes: {iy.size} pixels (esperado {REEF_MASK_PIXELS})")
    rows = np.rint((GRID_LAT0 - lat[iy]) / GRID_STEP).astype(np.int64)
    cols = np.rint((lon[ix] - GRID_LON0) / GRID_STEP).astype(np.int64)
    if not (np.allclose(GRID_LAT0 - rows * GRID_STEP, lat[iy], atol=1e-3)
            and np.allclose(GRID_LON0 + cols * GRID_STEP, lon[ix], atol=1e-3)):
        raise MarineHeatContractError("mascara de recifes: pixels fora da grade de 5 km")
    return ReefMask(rows, cols)


@dataclass(frozen=True)
class BaaCounts:
    day: date
    n_reef: int
    n_valid: int
    counts: tuple[int, ...]  # niveis 0..7


def parse_baa_counts(body: bytes, mask: ReefMask, expected_day: date) -> BaaCounts:
    ds = _dataset(body, f"BAA {expected_day}")
    try:
        day = _crw_day(ds, f"BAA {expected_day}")
        _check_grid(ds, f"BAA {expected_day}")
        var = ds.variables["bleaching_alert_area"]
        if int(getattr(var, "valid_max", -1)) != 7:
            raise MarineHeatContractError(f"BAA {expected_day}: produto nao e o de 8 categorias (0-7)")
        grid = np.ma.filled(var[0], 255)
    finally:
        ds.close()
    if day != expected_day:
        raise MarineHeatContractError(f"BAA: arquivo de {day}, esperado {expected_day}")
    values = np.asarray(grid)[mask.rows, mask.cols]
    valid = values[values <= 7]
    counts = tuple(int(c) for c in np.bincount(valid.astype(np.int64), minlength=8)[:8])
    if valid.size < mask.n_reef * 0.9:
        raise MarineHeatContractError(f"BAA {expected_day}: menos de 90% dos pixels de recife com dado")
    return BaaCounts(day, mask.n_reef, int(valid.size), counts)


@dataclass(frozen=True)
class MapCell:
    lat: float
    lon: float
    dhw_mean: float
    dhw_max: float
    n_px: int


def parse_dhw_map(body: bytes, expected_day: date) -> list[MapCell]:
    """Blocos de 0,25 grau (5x5 pixels) do DHW de 5 km na janela do mapa regional; so celulas com oceano."""
    ds = _dataset(body, f"DHW {expected_day}")
    try:
        day = _crw_day(ds, f"DHW {expected_day}")
        _check_grid(ds, f"DHW {expected_day}")
        r0 = round((GRID_LAT0 - (MAP_LAT[1] - GRID_STEP / 2)) / GRID_STEP)
        r1 = round((GRID_LAT0 - (MAP_LAT[0] + GRID_STEP / 2)) / GRID_STEP) + 1
        c0 = round(((MAP_LON[0] + GRID_STEP / 2) - GRID_LON0) / GRID_STEP)
        c1 = round(((MAP_LON[1] - GRID_STEP / 2) - GRID_LON0) / GRID_STEP) + 1
        block = np.ma.filled(ds.variables["degree_heating_week"][0, r0:r1, c0:c1].astype("f8"), np.nan)
    finally:
        ds.close()
    if day != expected_day:
        raise MarineHeatContractError(f"DHW: arquivo de {day}, esperado {expected_day}")
    k = round(MAP_CELL_DEG / GRID_STEP)
    ny, nx = block.shape[0] // k, block.shape[1] // k
    if (ny * k, nx * k) != block.shape:
        raise MarineHeatContractError("DHW: janela do mapa nao e multipla da celula")
    block[(block < 0) | (block > 100)] = np.nan
    cubes = block.reshape(ny, k, nx, k).transpose(0, 2, 1, 3).reshape(ny, nx, k * k)
    cells: list[MapCell] = []
    for i in range(ny):
        for j in range(nx):
            v = cubes[i, j]
            v = v[~np.isnan(v)]
            if v.size == 0:
                continue
            cells.append(MapCell(
                lat=round(MAP_LAT[1] - (i + 0.5) * MAP_CELL_DEG, 3),
                lon=round(MAP_LON[0] + (j + 0.5) * MAP_CELL_DEG, 3),
                dhw_mean=round(float(v.mean()), 2), dhw_max=round(float(v.max()), 2), n_px=int(v.size),
            ))
    if len(cells) < 1000:
        raise MarineHeatContractError(f"DHW {expected_day}: so {len(cells)} celulas com oceano no mapa")
    return cells
