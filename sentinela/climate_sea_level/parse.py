"""Parsers estritos das fontes do nivel do mar. Qualquer desvio de formato levanta SeaLevelContractError."""

from __future__ import annotations

import io
import math
import re
import zipfile
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np


class SeaLevelContractError(ValueError):
    """Arquivo fora do contrato esperado (formato, faixa, ordem)."""


# ---------- CU SLRG ----------

CU_HEADER = re.compile(r"^# Date\s+(\d{4}_rel\d+) w/ seasonal signals and GIA removed \(mm\)\s*$")
CU_ROW = re.compile(r"^\s*(\d{4}\.\d+)\s+(-?\d+\.\d+)\s*$")
CU_RELEASE_LINK = re.compile(r'href="/data/(\d{4})rel(\d+)(?:-0)?"')
CU_MIN_ROWS = 1000
CU_VALUE_RANGE = (-100.0, 300.0)


def cu_releases(html: str) -> list[str]:
    """Releases listadas na pagina /data do CU, da mais recente para a mais antiga (ex.: '2026_rel2')."""
    found = {(int(y), int(r)) for y, r in CU_RELEASE_LINK.findall(html)}
    return [f"{y}_rel{r}" for y, r in sorted(found, reverse=True)]


def decimal_year_to_date(t: float) -> date:
    year = int(math.floor(t))
    days = (date(year + 1, 1, 1) - date(year, 1, 1)).days
    return date(year, 1, 1) + timedelta(days=int(math.floor((t - year) * days + 1e-9)))


@dataclass(frozen=True)
class CuPoint:
    t: float
    value: float
    day: date


def parse_cu_series(text: str, *, release: str) -> list[CuPoint]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise SeaLevelContractError("CU: arquivo vazio")
    m = CU_HEADER.match(lines[0])
    if not m:
        raise SeaLevelContractError("CU: cabecalho inesperado")
    if m.group(1) != release:
        raise SeaLevelContractError(f"CU: cabecalho diz {m.group(1)}, URL diz {release}")
    out: list[CuPoint] = []
    for ln in lines[1:]:
        row = CU_ROW.match(ln)
        if not row:
            raise SeaLevelContractError(f"CU: linha fora do formato: {ln[:60]!r}")
        t, v = float(row.group(1)), float(row.group(2))
        if not (CU_VALUE_RANGE[0] <= v <= CU_VALUE_RANGE[1]):
            raise SeaLevelContractError(f"CU: valor fora da faixa em {t:.4f}: {v}")
        if out and t <= out[-1].t:
            raise SeaLevelContractError(f"CU: datas fora de ordem em {t:.4f}")
        out.append(CuPoint(t, v, decimal_year_to_date(t)))
    if len(out) < CU_MIN_ROWS:
        raise SeaLevelContractError(f"CU: so {len(out)} linhas (minimo {CU_MIN_ROWS})")
    if len({p.day for p in out}) != len(out):
        raise SeaLevelContractError("CU: duas amostras caem no mesmo dia")
    if out[0].t > 1993.1:
        raise SeaLevelContractError("CU: serie deveria comecar no fim de 1992")
    return out


CU_MAP_DESCRIPTION = re.compile(
    r"^University of Colorado Total Sea Level Change (\d{4}_rel\d+) \((\d{4}\.\d+) - (\d{4}\.\d+)\)$"
)


@dataclass(frozen=True)
class CuMap:
    release: str
    t0: float
    t1: float
    lat: np.ndarray
    lon: np.ndarray
    change_cm: np.ndarray  # NaN onde nao ha valor (terra/mascara)


def parse_cu_map(body: bytes, *, release: str) -> CuMap:
    import netCDF4  # dependencia ja existente (netcdf4)

    try:
        ds = netCDF4.Dataset("cu_map", memory=body)
    except OSError:
        raise SeaLevelContractError("CU mapa: nao e netCDF legivel") from None
    try:
        if set(ds.variables) != {"lat", "lon", "change"}:
            raise SeaLevelContractError(f"CU mapa: variaveis inesperadas {sorted(ds.variables)}")
        m = CU_MAP_DESCRIPTION.match(str(getattr(ds, "description", "")))
        if not m or m.group(1) != release:
            raise SeaLevelContractError("CU mapa: descricao/release inesperada")
        if getattr(ds.variables["change"], "units", "") != "cm":
            raise SeaLevelContractError("CU mapa: unidade diferente de cm")
        lat = np.asarray(ds.variables["lat"][:], dtype=float)
        lon = np.asarray(ds.variables["lon"][:], dtype=float)
        change = np.ma.filled(ds.variables["change"][:].astype(float), np.nan)
    finally:
        ds.close()
    if change.shape != (lat.size, lon.size) or lat.size < 180 or lon.size < 360:
        raise SeaLevelContractError("CU mapa: grade inesperada")
    lon = np.where(lon > 180, lon - 360, lon)
    finite = change[np.isfinite(change)]
    if finite.size == 0 or finite.min() < -200 or finite.max() > 200:
        raise SeaLevelContractError("CU mapa: valores fora da faixa (-200..200 cm)")
    return CuMap(m.group(1), float(m.group(2)), float(m.group(3)), lat, lon, change)


# ---------- PSMSL ----------

PSMSL_ROW = re.compile(r"^\s*(\d{4}\.\d{4});\s*(-?\d+);\s*(-?\d+);\s*(\d{3})\s*$")
PSMSL_MISSING = -99999


@dataclass(frozen=True)
class MonthValue:
    year: int
    month: int
    value_mm: float
    n_obs: int | None  # dias com dado (UHSLC); None no PSMSL


def psmsl_files_from_zip(body: bytes, members: list[str]) -> dict[str, str]:
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as zf:
            names = set(zf.namelist())
            out = {}
            for m in members:
                if m not in names:
                    raise SeaLevelContractError(f"PSMSL: {m} ausente no zip")
                info = zf.getinfo(m)
                if info.file_size > 200_000:
                    raise SeaLevelContractError(f"PSMSL: {m} grande demais")
                out[m] = zf.read(m).decode("ascii")
            return out
    except zipfile.BadZipFile:
        raise SeaLevelContractError("PSMSL: zip invalido") from None
    except UnicodeDecodeError:
        raise SeaLevelContractError("PSMSL: arquivo nao ASCII") from None


def parse_psmsl(text: str, *, label: str) -> tuple[list[MonthValue], int]:
    """(meses validos, meses com flag de atencao descartados)."""
    out: list[MonthValue] = []
    flagged = 0
    prev = None
    for ln in text.splitlines():
        if not ln.strip():
            continue
        m = PSMSL_ROW.match(ln)
        if not m:
            raise SeaLevelContractError(f"PSMSL {label}: linha fora do formato: {ln[:60]!r}")
        t, v, flag = float(m.group(1)), int(m.group(2)), m.group(4)
        year = int(math.floor(t))
        month = int(math.floor((t - year) * 12)) + 1
        if abs(t - (year + (month - 0.5) / 12)) > 0.001:
            raise SeaLevelContractError(f"PSMSL {label}: tempo {t} nao e meio de mes")
        key = year * 12 + month
        if prev is not None and key <= prev:
            raise SeaLevelContractError(f"PSMSL {label}: meses fora de ordem em {t}")
        prev = key
        if v == PSMSL_MISSING:
            continue
        if flag != "000":
            flagged += 1
            continue
        if not (0 <= v <= 12000):
            raise SeaLevelContractError(f"PSMSL {label}: valor fora da faixa em {t}: {v}")
        out.append(MonthValue(year, month, float(v), None))
    if not out:
        raise SeaLevelContractError(f"PSMSL {label}: nenhum mes valido")
    return out, flagged


# ---------- UHSLC (diario, Fast Delivery) ----------

UHSLC_ROW = re.compile(r"^(\d{4}),(\d{1,2}),(\d{1,2}),(-?\d+)$")
UHSLC_MISSING = -32767
UHSLC_MIN_DAYS = 20


def parse_uhslc_daily(text: str, *, label: str) -> list[tuple[date, float]]:
    out: list[tuple[date, float]] = []
    prev: date | None = None
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        m = UHSLC_ROW.match(ln)
        if not m:
            raise SeaLevelContractError(f"UHSLC {label}: linha fora do formato: {ln[:60]!r}")
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            raise SeaLevelContractError(f"UHSLC {label}: data invalida {ln!r}") from None
        if prev is not None and d <= prev:
            raise SeaLevelContractError(f"UHSLC {label}: datas fora de ordem em {d}")
        prev = d
        v = int(m.group(4))
        if v == UHSLC_MISSING:
            continue
        if not (0 <= v <= 10000):
            raise SeaLevelContractError(f"UHSLC {label}: valor fora da faixa em {d}: {v}")
        out.append((d, float(v)))
    if len(out) < 365:
        raise SeaLevelContractError(f"UHSLC {label}: so {len(out)} dias validos")
    return out


def monthly_means(days: list[tuple[date, float]], *, min_days: int = UHSLC_MIN_DAYS) -> tuple[list[MonthValue], int]:
    """(meses com >= min_days dias, meses descartados). Sem interpolacao."""
    groups: dict[tuple[int, int], list[float]] = {}
    for d, v in days:
        groups.setdefault((d.year, d.month), []).append(v)
    kept: list[MonthValue] = []
    dropped = 0
    for (y, m), vals in sorted(groups.items()):
        if len(vals) >= min_days:
            kept.append(MonthValue(y, m, round(sum(vals) / len(vals), 2), len(vals)))
        else:
            dropped += 1
    return kept, dropped


# ---------- NGL (MIDAS e tenv3) ----------

@dataclass(frozen=True)
class MidasRow:
    site: str
    t0: float
    t1: float
    years: float
    n_epochs: int
    up_mm_yr: float
    up_sigma_mm_yr: float
    n_steps: int
    lat: float
    lon: float


def parse_midas(text: str) -> dict[str, MidasRow]:
    out: dict[str, MidasRow] = {}
    for ln in text.splitlines():
        f = ln.split()
        if not f:
            continue
        if len(f) < 27 or f[1] != "MIDAS5":
            raise SeaLevelContractError(f"MIDAS: linha fora do formato: {ln[:40]!r}")
        try:
            lon = float(f[25])
            row = MidasRow(
                site=f[0],
                t0=float(f[2]),
                t1=float(f[3]),
                years=float(f[4]),
                n_epochs=int(f[5]),
                up_mm_yr=float(f[10]) * 1000.0,
                up_sigma_mm_yr=float(f[13]) * 1000.0,
                n_steps=int(f[23]),
                lat=float(f[24]),
                lon=lon - 360.0 if lon > 180 else lon,
            )
        except ValueError:
            raise SeaLevelContractError(f"MIDAS: numero invalido: {ln[:40]!r}") from None
        out[row.site] = row
    if len(out) < 100:
        raise SeaLevelContractError(f"MIDAS: so {len(out)} estacoes")
    return out


TENV3_HEADER = "site YYMMMDD yyyy.yyyy __MJD week d reflon _e0(m) __east(m) ____n0(m) _north(m) u0(m) ____up(m)"


def parse_tenv3(text: str, *, site: str) -> tuple[np.ndarray, np.ndarray]:
    """(tempo em ano decimal, vertical em mm). Vertical = u0 + up."""
    lines = text.splitlines()
    if not lines or not lines[0].startswith(TENV3_HEADER):
        raise SeaLevelContractError(f"tenv3 {site}: cabecalho inesperado")
    t: list[float] = []
    u: list[float] = []
    for ln in lines[1:]:
        f = ln.split()
        if not f:
            continue
        if f[0] != site or len(f) < 13:
            raise SeaLevelContractError(f"tenv3 {site}: linha fora do formato")
        t.append(float(f[2]))
        u.append((float(f[11]) + float(f[12])) * 1000.0)
    if len(t) < 2 or any(b <= a for a, b in zip(t, t[1:], strict=False)):
        raise SeaLevelContractError(f"tenv3 {site}: tempos fora de ordem ou vazios")
    return np.asarray(t), np.asarray(u)
