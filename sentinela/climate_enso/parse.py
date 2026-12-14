"""Parsers estritos (falha fechada) dos arquivos de texto do CPC e do PSL."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from .sources import SEASONS

ANOMALY_LIMIT = 5.0


class EnsoContractError(ValueError):
    """Arquivo fora do contrato esperado (cabecalho, sequencia, faixa)."""


@dataclass(frozen=True)
class SeasonValue:
    year: int  # ano do mes central
    month: int  # mes central (DJF -> 1 ... NDJ -> 12)
    anomaly: float
    sst_total: Optional[float] = None
    monthly_anomaly: Optional[float] = None

    @property
    def season_code(self) -> str:
        return SEASONS[self.month - 1]

    @property
    def center_month(self) -> str:
        return f"{self.year:04d}-{self.month:02d}-01"


def _num(token: str, what: str) -> float:
    try:
        value = float(token)
    except ValueError:
        raise EnsoContractError(f"{what}: valor nao numerico {token!r}") from None
    if not math.isfinite(value):
        raise EnsoContractError(f"{what}: valor nao finito")
    return value


def _check_anomaly(value: float, what: str) -> float:
    if not -ANOMALY_LIMIT <= value <= ANOMALY_LIMIT:
        raise EnsoContractError(f"{what}: anomalia fora de [-5, 5] ({value})")
    return value


def _next(year: int, month: int) -> tuple[int, int]:
    return (year + 1, 1) if month == 12 else (year, month + 1)


def parse_cpc_seasonal(text: str, *, with_total: bool) -> list[SeasonValue]:
    """oni.ascii.txt (SEAS YR TOTAL ANOM) ou RONI.ascii.txt (SEAS YR ANOM); YR = ano do mes central."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise EnsoContractError("arquivo vazio")
    expected = ["SEAS", "YR", "TOTAL", "ANOM"] if with_total else ["SEAS", "YR", "ANOM"]
    if lines[0].split() != expected:
        raise EnsoContractError(f"cabecalho inesperado: {lines[0].strip()!r}")
    out: list[SeasonValue] = []
    for n, line in enumerate(lines[1:], start=2):
        parts = line.split()
        if len(parts) != len(expected):
            raise EnsoContractError(f"linha {n}: {len(parts)} colunas")
        season, year_s = parts[0], parts[1]
        if season not in SEASONS or not year_s.isdigit():
            raise EnsoContractError(f"linha {n}: estacao/ano invalidos")
        month, year = SEASONS.index(season) + 1, int(year_s)
        anomaly = _check_anomaly(_num(parts[-1], f"linha {n}"), f"linha {n}")
        total = _num(parts[2], f"linha {n}") if with_total else None
        if total is not None and not 15.0 <= total <= 35.0:
            raise EnsoContractError(f"linha {n}: SST total fora de [15, 35] ({total})")
        if out:
            if (year, month) != _next(out[-1].year, out[-1].month):
                raise EnsoContractError(f"linha {n}: sequencia quebrada ({season} {year})")
        elif (year, month) != (1950, 1):
            raise EnsoContractError("serie deve comecar em DJF 1950")
        out.append(SeasonValue(year, month, anomaly, sst_total=total))
    return out


def parse_psl_monthly(text: str) -> dict[tuple[int, int], float]:
    """Formato padrao PSL: 'ano_ini ano_fim', linhas 'ano v1..v12', -99.99 = faltante, rodape descritivo."""
    lines = text.splitlines()
    if not lines or len(lines[0].split()) != 2:
        raise EnsoContractError("cabecalho PSL inesperado")
    first, last = (int(_num(t, "cabecalho PSL")) for t in lines[0].split())
    rows = lines[1 : 1 + (last - first + 1)]
    footer = " ".join(lines[1 + (last - first + 1) :]).upper()
    for needle in ("NINA34", "ERSST V6", "ANOMALY FROM 1981-2010"):
        if needle not in footer:
            raise EnsoContractError(f"rodape PSL sem {needle!r} (produto/base mudou?)")
    out: dict[tuple[int, int], float] = {}
    ended = False
    for i, line in enumerate(rows):
        parts = line.split()
        if len(parts) != 13 or int(_num(parts[0], "ano PSL")) != first + i:
            raise EnsoContractError(f"linha PSL {i + 2} fora do formato")
        for m, token in enumerate(parts[1:], start=1):
            value = _num(token, f"PSL {first + i}-{m:02d}")
            if value <= -99.0:
                ended = True
                continue
            if ended:
                raise EnsoContractError(f"PSL: valor depois de faltante em {first + i}-{m:02d}")
            out[(first + i, m)] = _check_anomaly(value, f"PSL {first + i}-{m:02d}")
    return out


OISST_HEADER = ["YR", "MON", "NINO1+2", "ANOM", "NINO3", "ANOM", "NINO4", "ANOM", "NINO3.4", "ANOM"]


def parse_cpc_oisst(text: str) -> dict[tuple[int, int], float]:
    """sstoi.indices (OISST v2.1, base 1991-2020): retorna a anomalia Nino 3.4 mensal."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines or lines[0].split() != OISST_HEADER:
        raise EnsoContractError("cabecalho sstoi.indices inesperado")
    out: dict[tuple[int, int], float] = {}
    prev: Optional[tuple[int, int]] = None
    for n, line in enumerate(lines[1:], start=2):
        parts = line.split()
        if len(parts) != 10:
            raise EnsoContractError(f"sstoi linha {n}: {len(parts)} colunas")
        key = (int(_num(parts[0], "ano")), int(_num(parts[1], "mes")))
        if prev is None and key != (1982, 1):
            raise EnsoContractError("sstoi deve comecar em 1982-01")
        if prev is not None and key != _next(*prev):
            raise EnsoContractError(f"sstoi linha {n}: sequencia quebrada")
        prev = key
        out[key] = _check_anomaly(_num(parts[9], f"sstoi linha {n}"), f"sstoi linha {n}")
    return out


def running_mean_3(monthly: dict[tuple[int, int], float]) -> list[SeasonValue]:
    """Media movel centrada de 3 meses (mesmo alinhamento do ONI: DJF -> centro em janeiro)."""
    out: list[SeasonValue] = []
    for (y, m) in sorted(monthly):
        prev = (y - 1, 12) if m == 1 else (y, m - 1)
        nxt = _next(y, m)
        if prev in monthly and nxt in monthly:
            mean = (monthly[prev] + monthly[(y, m)] + monthly[nxt]) / 3.0
            out.append(SeasonValue(y, m, round(mean, 3), monthly_anomaly=monthly[(y, m)]))
    return out
