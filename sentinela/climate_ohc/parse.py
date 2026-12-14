"""Parsers estritos dos arquivos de OHC (NOAA NCEI e JMA) e costura da serie anual 0-2000 m."""

from __future__ import annotations

import math
from dataclasses import dataclass

# Cabecalho por bacia (oceano inteiro, parte norte, parte sul), conferido nos arquivos de 14/12/2026.
NCEI_HEADERS: dict[str, tuple[str, ...]] = {
    "world": ("YEAR", "WO", "WOse", "NH", "NHse", "SH", "SHse"),
    "pacific": ("YEAR", "PO", "POse", "NP", "NPse", "SP", "SPse"),
    "atlantic": ("YEAR", "AO", "AOse", "NA", "NAse", "SA", "SAse"),
    "indian": ("YEAR", "IO", "IOse", "NI", "NIse", "SI", "SIse"),
}
JMA_COLUMNS = ("Year", "A(0-700)", "A(700-2000)", "A(0-2000)", "E(0-2000)")
QUARTER_FRACTION = {1: 0.125, 2: 0.375, 3: 0.625, 4: 0.875}
VALUE_MIN, VALUE_MAX = -80.0, 150.0
SE_MAX = 10.0
SUM_TOL = 0.01  # WO = NH + SH (observado: 0,001)
JMA_SUM_TOL = 0.02  # A(0-700) + A(700-2000) = A(0-2000) com arredondamento de 2 casas (observado: 0,01)
STITCH_YEAR = 2005
OVERLAP_YEARS = range(2005, 2010)  # 2010 difere de proposito (reprocessado no arquivo vivo)
OVERLAP_TOL = 0.01  # observado: max 0,003
QUARTER_ANNUAL_TOL = 0.01  # media dos 4 trimestres = anual (observado: max 0,001)
BASELINE_MEAN_LIMIT = 1.0  # media 1955-2006 deve ser ~0 (observado: -0,19 .. +0,12)


class OhcContractError(ValueError):
    """O arquivo nao segue o contrato documentado (formato, faixa, sequencia ou consistencia)."""


@dataclass(frozen=True)
class NceiRow:
    center: float
    year: int
    wo: float
    wo_se: float
    nh: float
    nh_se: float
    sh: float
    sh_se: float


@dataclass(frozen=True)
class JmaRow:
    year: int
    a700: float
    a700_2000: float
    a2000: float
    e2000: float


def _num(token: str, where: str) -> float:
    try:
        value = float(token)
    except ValueError:
        raise OhcContractError(f"{where}: numero invalido {token!r}") from None
    if not math.isfinite(value):
        raise OhcContractError(f"{where}: numero nao finito")
    return value


def parse_ncei(text: str, *, label: str, basin: str = "world", quarter: int | None = None) -> list[NceiRow]:
    """Arquivo anual (centro ano+0,5) ou trimestral (centro ano+0,125/0,375/0,625/0,875)."""
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines or tuple(lines[0].split()) != NCEI_HEADERS[basin]:
        raise OhcContractError(f"{label}: cabecalho inesperado")
    frac = 0.5 if quarter is None else QUARTER_FRACTION[quarter]
    rows: list[NceiRow] = []
    for n, line in enumerate(lines[1:], start=2):
        where = f"{label} linha {n}"
        parts = line.split()
        if len(parts) != 7:
            raise OhcContractError(f"{where}: {len(parts)} colunas (esperado 7)")
        center, wo, wo_se, nh, nh_se, sh, sh_se = (_num(p, where) for p in parts)
        year = math.floor(center)
        if abs(center - year - frac) > 1e-6:
            raise OhcContractError(f"{where}: centro {center} fora do padrao (ano+{frac})")
        for v in (wo, nh, sh):
            if not VALUE_MIN <= v <= VALUE_MAX:
                raise OhcContractError(f"{where}: valor {v} fora da faixa")
        for s in (wo_se, nh_se, sh_se):
            if not 0.0 <= s < SE_MAX:
                raise OhcContractError(f"{where}: erro-padrao {s} fora da faixa")
        if abs(nh + sh - wo) > SUM_TOL:
            raise OhcContractError(f"{where}: NH+SH ({nh + sh:.3f}) difere de WO ({wo:.3f})")
        if rows and year != rows[-1].year + 1:
            raise OhcContractError(f"{where}: sequencia quebrada ({rows[-1].year} -> {year})")
        rows.append(NceiRow(center, year, wo, wo_se, nh, nh_se, sh, sh_se))
    if not rows:
        raise OhcContractError(f"{label}: arquivo sem dados")
    return rows


def parse_jma(text: str) -> list[JmaRow]:
    lines = text.splitlines()
    header = "\n".join(line for line in lines if line.startswith("#"))
    for required in ("OHC[10**22 J]", "Region : GLOBAL", "Deviation from 1955 [0-700m]",
                     "Deviation from 1955 [0-2000m]", "confidence interval 95%"):
        if required not in header:
            raise OhcContractError(f"JMA: cabecalho sem {required!r} (unidade/base/regiao mudou?)")
    body = [line for line in lines if line.strip() and not line.startswith("#")]
    if not body or tuple(body[0].split()) != JMA_COLUMNS:
        raise OhcContractError("JMA: linha de colunas inesperada")
    rows: list[JmaRow] = []
    for n, line in enumerate(body[1:], start=2):
        where = f"JMA linha {n}"
        parts = line.split()
        if len(parts) != 5 or not parts[0].isdigit():
            raise OhcContractError(f"{where}: formato inesperado")
        year = int(parts[0])
        a700, a700_2000, a2000, e2000 = (_num(p, where) for p in parts[1:])
        for v in (a700, a700_2000, a2000):
            if not VALUE_MIN <= v <= VALUE_MAX:
                raise OhcContractError(f"{where}: valor {v} fora da faixa")
        if not 0.0 < e2000 < 20.0:
            raise OhcContractError(f"{where}: E(0-2000) {e2000} fora da faixa")
        if abs(a700 + a700_2000 - a2000) > JMA_SUM_TOL:
            raise OhcContractError(f"{where}: 0-700 + 700-2000 difere de 0-2000")
        expected = 1955 if not rows else rows[-1].year + 1
        if year != expected:
            raise OhcContractError(f"{where}: ano {year} (esperado {expected})")
        rows.append(JmaRow(year, a700, a700_2000, a2000, e2000))
    if not rows or (rows[0].a700, rows[0].a700_2000, rows[0].a2000) != (0.0, 0.0, 0.0):
        raise OhcContractError("JMA: 1955 deveria ser 0,00 (base 'Deviation from 1955')")
    return rows


def baseline_mean(rows: list[NceiRow]) -> float:
    sel = [r.wo for r in rows if 1955 <= r.year <= 2006]
    if len(sel) != 52:
        raise OhcContractError(f"periodo-base 1955-2006 incompleto ({len(sel)} anos)")
    return sum(sel) / len(sel)


def stitch_annual_2000(frozen: list[NceiRow], yearly: list[NceiRow], *, label: str) -> tuple[list[tuple[NceiRow, bool]], float]:
    """Costura: congelado para anos < 2005 e vivo para >= 2005. Retorna [(linha, veio_do_congelado)] e dif. de 2010."""
    if frozen[0].year != 1955 or frozen[-1].year != 2010 or len(frozen) != 56:
        raise OhcContractError(f"{label}: arquivo congelado fora do contrato 1955-2010")
    if yearly[0].year != STITCH_YEAR:
        raise OhcContractError(f"{label}: arquivo anual deveria comecar em {STITCH_YEAR}")
    old = {r.year: r for r in frozen}
    new = {r.year: r for r in yearly}
    for y in OVERLAP_YEARS:
        if y not in new:
            raise OhcContractError(f"{label}: arquivo anual sem {y} (sobreposicao)")
        for attr in ("wo", "nh", "sh"):
            d = abs(getattr(new[y], attr) - getattr(old[y], attr))
            if d > OVERLAP_TOL:
                raise OhcContractError(f"{label}: sobreposicao {y} {attr.upper()} difere {d:.3f} (> {OVERLAP_TOL})")
    diff_2010 = new[2010].wo - old[2010].wo if 2010 in new else float("nan")
    out = [(r, True) for r in frozen if r.year < STITCH_YEAR] + [(r, False) for r in yearly]
    return out, diff_2010


def check_quarters(quarters: dict[int, list[NceiRow]], annual: list[NceiRow], *, label: str) -> None:
    firsts = {q: rows[0].year for q, rows in quarters.items()}
    if len(set(firsts.values())) != 1:
        raise OhcContractError(f"{label}: trimestres comecam em anos diferentes {firsts}")
    last = [quarters[q][-1].year for q in (1, 2, 3, 4)]
    if not (last[0] >= last[1] >= last[2] >= last[3] >= last[0] - 1):
        raise OhcContractError(f"{label}: ultimos anos trimestrais inconsistentes {last}")
    by_year = {r.year: r.wo for r in annual}
    for year, value in by_year.items():
        vals = [next((r.wo for r in quarters[q] if r.year == year), None) for q in (1, 2, 3, 4)]
        if any(v is None for v in vals):
            continue
        mean = sum(vals) / 4  # type: ignore[arg-type]
        if abs(mean - value) > QUARTER_ANNUAL_TOL:
            raise OhcContractError(f"{label}: media dos trimestres de {year} ({mean:.3f}) difere do anual ({value:.3f})")
