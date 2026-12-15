"""Parsers estritos: produto de superficie do HOT, API/ERDDAP do BCO-DMO (BATS) e Mauna Loa (NOAA GML)."""

from __future__ import annotations

import csv
import io
import json
import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from .sources import BATS_CRUISE_KINDS, BATS_DATASET_ID, BATS_VARIABLES

HOT_COLUMNS = (
    "cruise", "days", "date", "temp", "sal", "phos", "sil", "DIC", "TA", "nDIC", "nTA", "pHmeas_25C",
    "pHmeas_insitu", "pHcalc_25C", "pHcalc_insitu", "pCO2calc_insitu", "pCO2calc_20C", "aragsatcalc_insitu",
    "calcsatcalc_insitu", "freeCO2_insitu", "carbonate_insitu", "notes",
)
HOT_EPOCH = date(1988, 10, 1)  # coluna "days": dias desde 01/10/1988 (readme)
HOT_MIN_ROWS = 300
HOT_MISSING = -999.0
# Faixas fisicas largas (observado em 15/12/2026 bem dentro: pH calc 8,026-8,151; pCO2 298-419 uatm).
HOT_RANGES: dict[str, tuple[float, float]] = {
    "temp": (15.0, 35.0), "sal": (33.0, 37.0), "phos": (0.0, 5.0), "sil": (0.0, 50.0),
    "DIC": (1800.0, 2200.0), "TA": (2100.0, 2500.0), "nDIC": (1800.0, 2200.0), "nTA": (2100.0, 2500.0),
    "pHmeas_25C": (7.6, 8.4), "pHmeas_insitu": (7.6, 8.4), "pHcalc_25C": (7.6, 8.4), "pHcalc_insitu": (7.6, 8.4),
    "pCO2calc_insitu": (150.0, 800.0), "pCO2calc_20C": (150.0, 800.0), "aragsatcalc_insitu": (1.0, 6.0),
    "calcsatcalc_insitu": (2.0, 9.0), "freeCO2_insitu": (0.0, 30.0), "carbonate_insitu": (100.0, 350.0),
}
BATS_RANGES: dict[str, tuple[float, float]] = {
    "depth": (0.0, 10.0), "Temperature": (10.0, 35.0), "Salinity": (34.0, 38.0), "CTD_Salinity": (34.0, 38.0),
    "CO2": (1800.0, 2300.0), "Alkalinity": (2200.0, 2500.0), "PO4": (0.0, 5.0), "Silicate": (0.0, 50.0),
}
BATS_MIN_ROWS = 400
MLO_HEADER = ("year", "month", "decimal date", "average", "deseasonalized", "ndays", "sdev", "unc")
MLO_RANGE = (250.0, 600.0)
MLO_MIN_ROWS = 700
# Ate abril/1974 os dados sao do SIO (Keeling) e o arquivo marca ndays/sdev/unc como negativos por FALTA DE
# INFORMACAO, nao por interpolacao (cabecalho do co2_mm_mlo.csv). So no periodo NOAA (>= maio/1974) ndays < 0
# indica mes interpolado.
MLO_NOAA_START = date(1974, 5, 1)


class AcidContractError(ValueError):
    """O arquivo nao segue o contrato documentado (formato, faixa, sequencia ou consistencia)."""


def _num(token: str, where: str) -> float:
    try:
        value = float(token)
    except ValueError:
        raise AcidContractError(f"{where}: numero invalido {token!r}") from None
    if not math.isfinite(value):
        raise AcidContractError(f"{where}: numero nao finito")
    return value


# ---------------------------------------------------------------- HOT

@dataclass(frozen=True)
class HotRow:
    cruise: int
    sample_date: date
    values: dict[str, Optional[float]]
    notes: str


@dataclass(frozen=True)
class HotProduct:
    last_updated: str
    rows: list[HotRow]


def parse_hot(text: str) -> HotProduct:
    lines = text.splitlines()
    header_at = next((i for i, ln in enumerate(lines[:20]) if ln.split("\t", 1)[0].strip() == "cruise"), None)
    if header_at is None:
        raise AcidContractError("HOT: cabecalho de colunas ausente")
    header = tuple(c.strip() for c in lines[header_at].split("\t"))
    if header != HOT_COLUMNS:
        raise AcidContractError(f"HOT: colunas inesperadas ({len(header)})")
    preamble = "\n".join(lines[:header_at])
    m = re.search(r"Last updated (.+?) by ", preamble)
    if not m or "Dore" not in preamble or "Proc Natl Acad Sci" not in preamble:
        raise AcidContractError("HOT: preambulo sem 'Last updated' ou sem a citacao de Dore et al. 2009")
    rows: list[HotRow] = []
    for n, line in enumerate(lines[header_at + 1 :], start=header_at + 2):
        if not line.strip():
            continue
        where = f"HOT linha {n}"
        parts = [p.strip() for p in line.split("\t")]
        if len(parts) == len(HOT_COLUMNS) - 1:
            parts.append("")  # coluna notes vazia sem o tab final
        if len(parts) != len(HOT_COLUMNS):
            raise AcidContractError(f"{where}: {len(parts)} colunas (esperado {len(HOT_COLUMNS)})")
        try:
            cruise, days = int(parts[0]), int(parts[1])
            when = datetime.strptime(parts[2], "%d-%b-%y").date()
        except ValueError:
            raise AcidContractError(f"{where}: cruzeiro/dias/data invalidos") from None
        if abs((when - HOT_EPOCH).days - days) > 1:
            raise AcidContractError(f"{where}: data {parts[2]} nao confere com days={days}")
        values: dict[str, Optional[float]] = {}
        for col, token in zip(HOT_COLUMNS[3:21], parts[3:21], strict=True):
            v = _num(token, f"{where} {col}")
            if v == HOT_MISSING:
                values[col] = None
                continue
            lo, hi = HOT_RANGES[col]
            if not lo <= v <= hi:
                raise AcidContractError(f"{where}: {col}={v} fora de [{lo}, {hi}]")
            values[col] = v
        notes = parts[21]
        if notes and not re.fullmatch(r"[a-z]+", notes):
            raise AcidContractError(f"{where}: notas invalidas {notes!r}")
        if rows and (cruise <= rows[-1].cruise or when < rows[-1].sample_date):
            raise AcidContractError(f"{where}: cruzeiro/data fora de ordem")
        rows.append(HotRow(cruise, when, values, notes))
    if len(rows) < HOT_MIN_ROWS:
        raise AcidContractError(f"HOT: {len(rows)} cruzeiros (< {HOT_MIN_ROWS})")
    return HotProduct(m.group(1).strip(), rows)


# ---------------------------------------------------------------- BATS (BCO-DMO)

def _walk(obj: Any, key_suffix: str) -> list[Any]:
    found: list[Any] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k.endswith(key_suffix):
                found.append(v)
            found.extend(_walk(v, key_suffix))
    elif isinstance(obj, list):
        for v in obj:
            found.extend(_walk(v, key_suffix))
    return found


def _literals(values: list[Any]) -> list[str]:
    out: list[str] = []
    for v in values:
        for item in v if isinstance(v, list) else [v]:
            if isinstance(item, dict) and "@value" in item:
                out.append(str(item["@value"]))
            elif isinstance(item, dict) and "@id" in item:
                out.append(str(item["@id"]))
    return out


@dataclass(frozen=True)
class BatsVersion:
    version: int
    issued: str


def parse_bats_api(text: str) -> BatsVersion:
    """JSON-LD de https://www.bco-dmo.org/api/dataset/3782: versao vigente e data da versao."""
    try:
        doc = json.loads(text)
    except ValueError:
        raise AcidContractError("BATS API: JSON invalido") from None
    dataset = f"http://lod.bco-dmo.org/id/dataset/{BATS_DATASET_ID}"
    graph = doc.get("@graph") if isinstance(doc, dict) else None
    node = None
    for item in graph if isinstance(graph, list) else []:
        if isinstance(item, dict) and isinstance(item.get(dataset), dict):
            node = item[dataset]
            break
    if node is None:
        raise AcidContractError("BATS API: no do dataset 3782 ausente")
    versions = sorted(set(_literals(_walk(node, "versionLabel"))))
    issued = sorted(set(_literals(_walk(node, "/issued"))))
    rights = _literals(_walk(node, "/rights"))
    if len(versions) != 1 or not versions[0].isdigit():
        raise AcidContractError(f"BATS API: versionLabel ambiguo {versions}")
    if len(issued) != 1 or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", issued[0]):
        raise AcidContractError("BATS API: data da versao ausente")
    if "https://creativecommons.org/licenses/by/4.0/" not in rights:
        raise AcidContractError("BATS API: licenca CC BY 4.0 ausente")
    return BatsVersion(int(versions[0]), issued[0])


def parse_bats_info(text: str) -> dict[str, str]:
    """index.csv do ERDDAP: atributos globais (doi, time_coverage_end) e nomes das variaveis."""
    out: dict[str, str] = {}
    variables: list[str] = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) >= 5 and row[0] == "attribute" and row[1] == "NC_GLOBAL":
            out[row[2]] = row[4]
        elif len(row) >= 2 and row[0] == "variable":
            variables.append(row[1])
    out["_variables"] = ",".join(variables)
    if "doi" not in out or "time_coverage_end" not in out:
        raise AcidContractError("BATS ERDDAP: info sem doi/time_coverage_end")
    return out


@dataclass(frozen=True)
class BatsBottle:
    time: datetime
    cruise: int
    cruise_type: str
    values: dict[str, Optional[float]]
    flags: dict[str, str]


def _flag(token: str, where: str) -> str:
    if not re.fullmatch(r"-?\d", token):
        raise AcidContractError(f"{where}: flag invalido {token!r}")
    return token


def parse_bats_csv(text: str) -> list[BatsBottle]:
    reader = list(csv.reader(io.StringIO(text)))
    if len(reader) < 2 or tuple(reader[0]) != BATS_VARIABLES or reader[1][0] != "UTC":
        raise AcidContractError("BATS: cabecalho ERDDAP inesperado")
    flag_cols = {c for c in BATS_VARIABLES if c.startswith("QF_")}
    out: list[BatsBottle] = []
    for n, row in enumerate(reader[2:], start=3):
        where = f"BATS linha {n}"
        if len(row) != len(BATS_VARIABLES):
            raise AcidContractError(f"{where}: {len(row)} colunas")
        rec = dict(zip(BATS_VARIABLES, row, strict=True))
        try:
            when = datetime.strptime(rec["time"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            cruise = int(rec["Cruise_num"])
        except ValueError:
            raise AcidContractError(f"{where}: data/cruzeiro invalidos") from None
        if rec["Cruise_type"] not in BATS_CRUISE_KINDS:
            raise AcidContractError(f"{where}: tipo de cruzeiro desconhecido {rec['Cruise_type']!r}")
        flags = {c: _flag(rec[c], where) for c in flag_cols}
        values: dict[str, Optional[float]] = {}
        for col, (lo, hi) in BATS_RANGES.items():
            token = rec[col]
            if token in ("NaN", ""):
                values[col] = None
                continue
            v = _num(token, f"{where} {col}")
            qf = {"depth": "QF_Depth", "Temperature": "QF_Temp", "Salinity": "QF_Salinity", "CTD_Salinity": "QF_CTD_Sal",
                  "CO2": "QF_DIC", "Alkalinity": "QF_Alk", "PO4": "QF_PO4", "Silicate": "QF_Silicate"}[col]
            # Faixa so e exigida em valor marcado como bom (flag 2); suspeitos/ruins nem entram no calculo.
            if flags[qf] == "2" and not lo <= v <= hi:
                raise AcidContractError(f"{where}: {col}={v} fora de [{lo}, {hi}] com flag 2")
            values[col] = v
        out.append(BatsBottle(when, cruise, rec["Cruise_type"], values, flags))
    if len(out) < BATS_MIN_ROWS:
        raise AcidContractError(f"BATS: {len(out)} garrafas (< {BATS_MIN_ROWS})")
    return out


# ---------------------------------------------------------------- Mauna Loa

@dataclass(frozen=True)
class MloRow:
    month: date
    average: float
    deseasonalized: Optional[float]
    ndays: Optional[int]
    interpolated: bool


def parse_mlo(text: str) -> list[MloRow]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines or tuple(c.strip().lower() for c in lines[0].split(",")) != MLO_HEADER:
        raise AcidContractError("Mauna Loa: cabecalho inesperado")
    rows: list[MloRow] = []
    for n, line in enumerate(lines[1:], start=2):
        where = f"Mauna Loa linha {n}"
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != len(MLO_HEADER):
            raise AcidContractError(f"{where}: {len(parts)} colunas")
        try:
            month = date(int(parts[0]), int(parts[1]), 1)
            ndays = int(parts[5])
        except ValueError:
            raise AcidContractError(f"{where}: ano/mes/ndays invalidos") from None
        avg = _num(parts[3], where)
        if avg <= -99:
            continue  # convencao historica -99.99 = ausente: nao entra (sem preencher)
        if not MLO_RANGE[0] <= avg <= MLO_RANGE[1]:
            raise AcidContractError(f"{where}: media {avg} fora da faixa")
        des = _num(parts[4], where)
        des_v = des if des > -99 else None
        if des_v is not None and not MLO_RANGE[0] <= des_v <= MLO_RANGE[1]:
            raise AcidContractError(f"{where}: dessazonalizada {des} fora da faixa")
        if rows and month <= rows[-1].month:
            raise AcidContractError(f"{where}: meses fora de ordem")
        interpolated = ndays < 0 and month >= MLO_NOAA_START
        rows.append(MloRow(month, avg, des_v, ndays if ndays >= 0 else None, interpolated))
    if len(rows) < MLO_MIN_ROWS:
        raise AcidContractError(f"Mauna Loa: {len(rows)} meses (< {MLO_MIN_ROWS})")
    return rows


def mean_date(times: list[datetime]) -> date:
    base = min(times)
    offset = sum((t - base).total_seconds() for t in times) / len(times)
    return (base + timedelta(seconds=offset)).date()
