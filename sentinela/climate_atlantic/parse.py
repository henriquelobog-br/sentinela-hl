"""Parsers da Fase Atlantico: formato padrao do NOAA PSL (TNA/TSA), netCDF do RAPID e pagina de download do RAPID.

Nada e interpolado: faltante do PSL (-99.99) nao vira linha; o RAPID nao pode ter NaN.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from .sources import (
    BASE_YEARS,
    PSL_FIRST_YEAR,
    RAPID_DOI_RE,
    RAPID_FIRST_MONTH,
    RAPID_VERSION_RE,
    SST_LABELS,
    SST_PRODUCT,
    TNA_KEY,
    version_sort_key,
)

PSL_ROW = re.compile(r"^\s*(\d{4})((?:\s+-?\d+(?:\.\d+)?){12})\s*$")
PSL_HEADER = re.compile(r"^\s*(\d{4})\s+(\d{4})\s*$")
PSL_MISSING = re.compile(r"^\s*(-9\d(?:\.\d+)?)\s*$")
ANOMALY_LIMIT = 3.0  # degC; observado 1948-2026: -1,42 a +1,41
BASE_MEAN_TOL = 0.03  # media 1991-2020 por mes do calendario (observado <= 0,001; base 1951-2000 daria ~0,15-0,42)
RAPID_TIME_UNITS = "days since 1950-01-01"
RAPID_MIN_MONTHS = 240
RAPID_RANGES = {"amoc_sv": (0.0, 40.0), "florida_straits_sv": (15.0, 45.0), "ekman_sv": (-15.0, 20.0), "umo_sv": (-35.0, -5.0)}
LAYER_VARS = {"florida_straits_sv": "trans_FC_1m", "ekman_sv": "trans_ekm_1m", "umo_sv": "trans_UMO_1m"}


class AtlanticContractError(ValueError):
    """Arquivo fora do contrato esperado (falha fechada: nada da fonte e gravado)."""


# ---------------------------------------------------------------- PSL

@dataclass(frozen=True)
class PslSeries:
    key: str
    first_year: int
    last_year: int
    missing: float
    values: dict[str, float]  # 'AAAA-MM-01' -> anomalia
    footer: str


def parse_psl(text: str, key: str, today: date) -> PslSeries:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise AtlanticContractError(f"{key}: arquivo vazio")
    head = PSL_HEADER.match(lines[0])
    if not head:
        raise AtlanticContractError(f"{key}: primeira linha nao e 'ano_inicial ano_final'")
    first, last = int(head.group(1)), int(head.group(2))
    if first != PSL_FIRST_YEAR or not first <= last <= today.year:
        raise AtlanticContractError(f"{key}: anos {first}-{last} fora do contrato")
    rows = lines[1 : 1 + (last - first + 1)]
    if len(rows) != last - first + 1:
        raise AtlanticContractError(f"{key}: faltam linhas de ano")
    tail = lines[1 + len(rows) :]
    if not tail or not PSL_MISSING.match(tail[0]):
        raise AtlanticContractError(f"{key}: linha do codigo de faltante ausente depois do ultimo ano")
    missing = float(tail[0])
    footer = "\n".join(t.strip() for t in tail[1:])
    values: dict[str, float] = {}
    for i, row in enumerate(rows):
        m = PSL_ROW.match(row)
        if not m or int(m.group(1)) != first + i:
            raise AtlanticContractError(f"{key}: linha de dados invalida para o ano {first + i}")
        year = first + i
        for month, raw in enumerate(m.group(2).split(), start=1):
            v = float(raw)
            if math.isclose(v, missing, abs_tol=1e-6):
                continue
            if not math.isfinite(v) or abs(v) > ANOMALY_LIMIT:
                raise AtlanticContractError(f"{key}: {year}-{month:02d} valor {v} fora de +-{ANOMALY_LIMIT}")
            if (year, month) >= (today.year, today.month):
                raise AtlanticContractError(f"{key}: mes {year}-{month:02d} nao fechado ainda")
            values[f"{year}-{month:02d}-01"] = v
    if not values:
        raise AtlanticContractError(f"{key}: sem valores")
    months = sorted(values)
    # Sem buracos no meio da serie: so o fim pode faltar (meses ainda nao publicados).
    expected = _month_range(months[0], months[-1])
    if months != expected:
        raise AtlanticContractError(f"{key}: lacuna interna na serie ({len(expected) - len(months)} meses)")
    return PslSeries(key, first, last, missing, values, footer)


def _month_range(first: str, last: str) -> list[str]:
    y, m = int(first[:4]), int(first[5:7])
    ly, lm = int(last[:4]), int(last[5:7])
    out = []
    while (y, m) <= (ly, lm):
        out.append(f"{y}-{m:02d}-01")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def psl_canary(series: PslSeries) -> list[str]:
    """Canario do periodo-base: rodape (produto/base no TNA, rotulo em ambos) e media 1991-2020 ~ 0 por mes."""
    errors: list[str] = []
    label = SST_LABELS[series.key]
    if label not in series.footer.split():
        errors.append(f"{series.key}: rodape sem o rotulo {label}")
    if series.key == TNA_KEY:
        if SST_PRODUCT not in series.footer:
            errors.append(f"{series.key}: rodape nao cita {SST_PRODUCT}")
        if "Climo 1991-2020" not in series.footer:
            errors.append(f"{series.key}: rodape nao cita 'Climo 1991-2020' (periodo-base mudou?)")
    for month in range(1, 13):
        vals = [series.values.get(f"{y}-{month:02d}-01") for y in range(BASE_YEARS[0], BASE_YEARS[1] + 1)]
        if any(v is None for v in vals):
            errors.append(f"{series.key}: faltam meses no periodo-base 1991-2020")
            break
        mean = sum(vals) / len(vals)  # type: ignore[arg-type]
        if abs(mean) > BASE_MEAN_TOL:
            errors.append(f"{series.key}: media 1991-2020 do mes {month:02d} = {mean:+.3f} (esperado ~0; periodo-base mudou?)")
            break
    return errors


# ---------------------------------------------------------------- RAPID

@dataclass(frozen=True)
class RapidRelease:
    version: str
    doi: str
    coverage_end: str
    months: list[str]
    mid_dates: list[str]
    columns: dict[str, list[float]] = field(default_factory=dict)


def _open(body: bytes, what: str):
    try:
        import netCDF4  # dependencia ja travada no uv.lock (netcdf4 1.7.4)

        return netCDF4.Dataset(what, mode="r", memory=body)
    except Exception as exc:  # noqa: BLE001 - qualquer falha de leitura e contrato quebrado
        raise AtlanticContractError(f"{what}: netCDF ilegivel ({type(exc).__name__})") from None


def _attr(obj, *names: str) -> Optional[str]:
    for n in names:
        if n in obj.ncattrs():
            return str(obj.getncattr(n)).strip()
    return None


def _units(ds, name: str) -> str:
    var = ds.variables.get(name)
    return (_attr(var, "Units", "units") or "") if var is not None else ""


def _floats(ds, name: str, what: str) -> list[float]:
    if name not in ds.variables:
        raise AtlanticContractError(f"{what}: variavel {name} ausente")
    raw = ds.variables[name][:]
    if hasattr(raw, "mask") and bool(getattr(raw.mask, "any", lambda: raw.mask)()):
        raise AtlanticContractError(f"{what}: {name} tem valores mascarados")
    out = [float(x) for x in raw.tolist()]
    if not all(math.isfinite(x) for x in out):
        raise AtlanticContractError(f"{what}: {name} tem NaN/infinito")
    return out


def _time(ds, what: str) -> list[float]:
    if _units(ds, "time_1m") != RAPID_TIME_UNITS:
        raise AtlanticContractError(f"{what}: time_1m ausente ou com unidade inesperada")
    return _floats(ds, "time_1m", what)


def _check_globals(ds, what: str, version: str) -> tuple[str, str]:
    got = _attr(ds, "Dataset_version")
    if got != version or not RAPID_VERSION_RE.match(got or ""):
        raise AtlanticContractError(f"{what}: Dataset_version {got!r} difere da versao esperada {version}")
    doi = _attr(ds, "DOI") or ""
    if not RAPID_DOI_RE.match(doi):
        raise AtlanticContractError(f"{what}: DOI fora do padrao")
    if _attr(ds, "time_coverage_start") != "2004-04-15":
        raise AtlanticContractError(f"{what}: inicio da cobertura inesperado")
    return doi, _attr(ds, "time_coverage_end") or ""


def parse_rapid(transports: bytes, layers: bytes, version: str, today: date) -> RapidRelease:
    t_ds = _open(transports, "RAPID_transports")
    l_ds = _open(layers, "RAPID_layers")
    try:
        doi, end = _check_globals(t_ds, "RAPID_transports", version)
        doi2, end2 = _check_globals(l_ds, "RAPID_layers", version)
        if doi2 != doi or end2 != end:
            raise AtlanticContractError("RAPID: DOI/cobertura diferem entre transports e layers")
        if _units(t_ds, "amoc_depth_1m") != "Sv":
            raise AtlanticContractError("RAPID_transports: amoc_depth_1m ausente ou sem unidade Sv")
        times = _time(t_ds, "RAPID_transports")
        if _time(l_ds, "RAPID_layers") != times:
            raise AtlanticContractError("RAPID: tempos de transports e layers diferem")
        cols = {"amoc_sv": _floats(t_ds, "amoc_depth_1m", "RAPID_transports")}
        for col, var in LAYER_VARS.items():
            if not _units(l_ds, var).startswith("Sv"):
                raise AtlanticContractError(f"RAPID_layers: {var} ausente ou sem unidade Sv")
            cols[col] = _floats(l_ds, var, "RAPID_layers")
    finally:
        t_ds.close()
        l_ds.close()
    if len(times) < RAPID_MIN_MONTHS:
        raise AtlanticContractError(f"RAPID: so {len(times)} meses (< {RAPID_MIN_MONTHS})")
    base = date(1950, 1, 1)
    mids, months = [], []
    for i, t in enumerate(times):
        if i and not 28.0 <= t - times[i - 1] <= 31.0:
            raise AtlanticContractError(f"RAPID: passo de tempo {t - times[i - 1]} dias fora de 28-31")
        d = base + timedelta(days=t)
        mids.append(d.isoformat())
        months.append(f"{d.year}-{d.month:02d}-01")
    if len(set(months)) != len(months) or months[0] != RAPID_FIRST_MONTH:
        raise AtlanticContractError("RAPID: meses repetidos ou inicio diferente de 2004-04")
    if months[-1] >= f"{today.year}-{today.month:02d}-01":
        raise AtlanticContractError("RAPID: mes no futuro")
    if end and end[:7] != months[-1][:7]:
        raise AtlanticContractError(f"RAPID: time_coverage_end {end} difere do ultimo mes {months[-1][:7]}")
    for col, (lo, hi) in RAPID_RANGES.items():
        bad = [months[i] for i, v in enumerate(cols[col]) if not lo <= v <= hi]
        if bad:
            raise AtlanticContractError(f"RAPID: {col} fora de {lo}..{hi} em {bad[0]}")
    return RapidRelease(version, doi, end, months, mids, cols)


# ---------------------------------------------------------------- descoberta da versao

DOWNLOAD_NAME = re.compile(r"RAPID_(transports|layers)_(v[0-9]{4}[.-][0-9a-z]{1,8})\.nc")


def discover_version(html: str) -> Optional[str]:
    """Versao mais nova que tenha OS DOIS arquivos (transports e layers) citados na pagina de download."""
    found: dict[str, set[str]] = {}
    for kind, ver in DOWNLOAD_NAME.findall(html):
        found.setdefault(ver, set()).add(kind)
    complete = [v for v, kinds in found.items() if kinds == {"transports", "layers"}]
    if not complete:
        return None
    return max(complete, key=version_sort_key)
