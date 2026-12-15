"""Leitores estritos: lista de arquivos do GRIIDC, planilha "O2 area.xlsx" (CC0) e CSV curado dos comunicados NOAA.

Qualquer desvio de contrato (cabecalho, tipo, faixa, ordem, duplicado, ano faltando/sobrando) levanta
HypoxiaContractError: nada e corrigido nem interpolado em silencio.
"""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from dataclasses import dataclass
from datetime import date
from typing import Optional
from xml.etree import ElementTree as ET

from .sources import (
    GRIIDC_FILE_NAME,
    GRIIDC_FIRST_YEAR,
    GRIIDC_LAST_YEAR,
    NOAA_FIRST_YEAR,
    NOAA_URL_PREFIXES,
    YEARS_WITHOUT_VALUE,
    sq_mi_to_km2,
)

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
XLSX_HEADER = ("Year", "Dates of mapping", "area (km2)")
MAPPING_DATES_RE = re.compile(r"^\d{1,2}/\d{1,2} - \d{1,2}/\d{1,2}$")
CELL_RE = re.compile(r"^([A-Z]+)([0-9]+)$")
MAX_AREA_KM2 = 40000
MAX_XML_BYTES = 1_000_000
NOAA_HEADER = ("obs_year", "published_value", "published_unit", "area_km2", "km2_converted",
               "source_published_on", "source_url", "quote", "note")


class HypoxiaContractError(ValueError):
    """Fonte fora do contrato esperado."""


@dataclass(frozen=True)
class GriidcRow:
    year: int
    mapping_dates: str
    area_km2: int


@dataclass(frozen=True)
class NoaaRow:
    year: int
    published_value: int
    published_unit: str
    area_km2: int
    km2_converted: bool
    published_on: str
    url: str
    quote: str
    note: Optional[str]


def parse_file_list(body: bytes) -> int:
    """Lista JSON da submissao do GRIIDC -> fileId do arquivo de areas (nome exato, nao diretorio)."""
    try:
        items = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HypoxiaContractError("lista do GRIIDC nao e JSON") from None
    if not isinstance(items, list):
        raise HypoxiaContractError("lista do GRIIDC fora do contrato")
    hits = [i for i in items if isinstance(i, dict) and i.get("name") == GRIIDC_FILE_NAME and i.get("isDirectory") is False]
    if len(hits) != 1:
        raise HypoxiaContractError(f"lista do GRIIDC: {len(hits)} arquivos com o nome esperado")
    file_id = hits[0].get("fileId")
    if not isinstance(file_id, int) or isinstance(file_id, bool) or file_id <= 0:
        raise HypoxiaContractError("lista do GRIIDC: fileId invalido")
    return file_id


def _xml(z: zipfile.ZipFile, name: str) -> ET.Element:
    try:
        info = z.getinfo(name)
    except KeyError:
        raise HypoxiaContractError(f"xlsx sem {name}") from None
    if info.file_size > MAX_XML_BYTES:
        raise HypoxiaContractError(f"xlsx: {name} grande demais")
    raw = z.read(name)
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise HypoxiaContractError(f"xlsx: {name} com DTD/entidade (recusado)")
    try:
        return ET.fromstring(raw)
    except ET.ParseError:
        raise HypoxiaContractError(f"xlsx: {name} invalido") from None


def _cells(body: bytes) -> dict[int, dict[str, str]]:
    try:
        z = zipfile.ZipFile(io.BytesIO(body))
    except zipfile.BadZipFile:
        raise HypoxiaContractError("arquivo do GRIIDC nao e xlsx") from None
    with z:
        sheets = sorted(n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet[0-9]+\.xml", n))
        if sheets != ["xl/worksheets/sheet1.xml"]:
            raise HypoxiaContractError(f"xlsx: esperava 1 planilha, achei {len(sheets)}")
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in _xml(z, "xl/sharedStrings.xml").findall(f"{NS}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{NS}t")))
        rows: dict[int, dict[str, str]] = {}
        for row in _xml(z, sheets[0]).iter(f"{NS}row"):
            for c in row.findall(f"{NS}c"):
                m = CELL_RE.match(c.get("r") or "")
                if not m:
                    raise HypoxiaContractError("xlsx: referencia de celula invalida")
                v = c.find(f"{NS}v")
                text = v.text if v is not None and v.text is not None else ""
                if c.get("t") == "s" and text:
                    try:
                        text = shared[int(text)]
                    except (ValueError, IndexError):
                        raise HypoxiaContractError("xlsx: string compartilhada invalida") from None
                rows.setdefault(int(m.group(2)), {})[m.group(1)] = text
    return rows


def _int(text: str, what: str) -> int:
    try:
        value = float(text)
    except ValueError:
        raise HypoxiaContractError(f"{what}: nao numerico") from None
    if value != int(value):
        raise HypoxiaContractError(f"{what}: esperava inteiro")
    return int(value)


def parse_griidc_xlsx(body: bytes) -> list[GriidcRow]:
    rows = _cells(body)
    if not rows or min(rows) != 1:
        raise HypoxiaContractError("xlsx: sem cabecalho na linha 1")
    header = tuple(rows[1].get(col, "").strip() for col in ("A", "B", "C"))
    if header != XLSX_HEADER or set(rows[1]) != {"A", "B", "C"}:
        raise HypoxiaContractError(f"xlsx: cabecalho inesperado {header}")
    out: list[GriidcRow] = []
    for n in sorted(rows)[1:]:
        cells = rows[n]
        if set(cells) - {"A", "B", "C"}:
            raise HypoxiaContractError(f"xlsx: coluna extra na linha {n}")
        if not any(v.strip() for v in cells.values()):
            continue
        year = _int(cells.get("A", ""), f"ano (linha {n})")
        dates = cells.get("B", "").strip()
        area = _int(cells.get("C", ""), f"area {year}")
        if not GRIIDC_FIRST_YEAR <= year <= GRIIDC_LAST_YEAR:
            raise HypoxiaContractError(f"ano fora de {GRIIDC_FIRST_YEAR}-{GRIIDC_LAST_YEAR}: {year}")
        if out and year <= out[-1].year:
            raise HypoxiaContractError(f"anos fora de ordem ou duplicados em {year}")
        if not MAPPING_DATES_RE.match(dates):
            raise HypoxiaContractError(f"datas de mapeamento invalidas em {year}")
        if not 0 <= area <= MAX_AREA_KM2:
            raise HypoxiaContractError(f"area fora da faixa em {year}")
        out.append(GriidcRow(year, dates, area))
    years = {r.year for r in out}
    missing = set(range(GRIIDC_FIRST_YEAR, GRIIDC_LAST_YEAR + 1)) - years
    if missing != {y for y in YEARS_WITHOUT_VALUE if y <= GRIIDC_LAST_YEAR}:
        raise HypoxiaContractError(f"anos sem valor inesperados: {sorted(missing)}")
    return out


def _fmt(value: int) -> str:
    return f"{value:,}"


def parse_noaa_csv(text: str, *, today: date) -> list[NoaaRow]:
    reader = csv.reader(io.StringIO(text))
    try:
        header = tuple(next(reader))
    except StopIteration:
        raise HypoxiaContractError("CSV NOAA vazio") from None
    if header != NOAA_HEADER:
        raise HypoxiaContractError(f"CSV NOAA: cabecalho inesperado {header}")
    out: list[NoaaRow] = []
    for n, raw in enumerate(reader, start=2):
        if not raw:
            continue
        if len(raw) != len(NOAA_HEADER):
            raise HypoxiaContractError(f"CSV NOAA linha {n}: {len(raw)} colunas")
        rec = dict(zip(NOAA_HEADER, (v.strip() for v in raw)))
        year = _int(rec["obs_year"], f"CSV NOAA linha {n} ano")
        value = _int(rec["published_value"], f"CSV NOAA {year} valor")
        area = _int(rec["area_km2"], f"CSV NOAA {year} area")
        unit = rec["published_unit"]
        converted = {"true": True, "false": False}.get(rec["km2_converted"])
        if converted is None:
            raise HypoxiaContractError(f"CSV NOAA {year}: km2_converted deve ser true/false")
        if year < NOAA_FIRST_YEAR or year > today.year or year in YEARS_WITHOUT_VALUE:
            raise HypoxiaContractError(f"CSV NOAA: ano nao permitido {year}")
        if out and year <= out[-1].year:
            raise HypoxiaContractError(f"CSV NOAA: anos fora de ordem ou duplicados em {year}")
        if unit == "sq_mi":
            if not converted or area != sq_mi_to_km2(value):
                raise HypoxiaContractError(f"CSV NOAA {year}: conversao mi2->km2 inconsistente")
            phrase = f"{_fmt(value)} square miles"
        elif unit == "km2":
            if converted or area != value:
                raise HypoxiaContractError(f"CSV NOAA {year}: km2 publicado nao pode ser convertido")
            phrase = f"{_fmt(value)} square kilometers"
        else:
            raise HypoxiaContractError(f"CSV NOAA {year}: unidade invalida")
        if not 0 <= area <= MAX_AREA_KM2:
            raise HypoxiaContractError(f"CSV NOAA {year}: area fora da faixa")
        if phrase not in rec["quote"]:
            raise HypoxiaContractError(f"CSV NOAA {year}: o trecho citado nao contem '{phrase}'")
        url = rec["source_url"]
        if not url.startswith(NOAA_URL_PREFIXES) or not re.fullmatch(r"https://www\.noaa\.gov/(media|news)-release/[a-z0-9-]+", url):
            raise HypoxiaContractError(f"CSV NOAA {year}: URL fora do padrao noaa.gov")
        try:
            published = date.fromisoformat(rec["source_published_on"])
        except ValueError:
            raise HypoxiaContractError(f"CSV NOAA {year}: data invalida") from None
        if published.year != year or published > today:
            raise HypoxiaContractError(f"CSV NOAA {year}: data do comunicado incoerente")
        out.append(NoaaRow(year, value, unit, area, converted, published.isoformat(), url, rec["quote"], rec["note"] or None))
    if not out:
        raise HypoxiaContractError("CSV NOAA sem linhas")
    return out
