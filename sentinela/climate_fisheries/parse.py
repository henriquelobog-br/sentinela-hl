"""Leitura do zip da FAO (Capture_AAAA.N.N.zip), do indice de edicoes e do CSV curado de estoques.

Tudo com a biblioteca padrao (csv/zipfile). Qualquer desvio do contrato levanta
FisheriesContractError e nada e gravado.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .sources import (
    AQUATIC_ANIMALS,
    FIRST_YEAR,
    INLAND_AREAS,
    MARINE_AREAS,
    MEASURE_TONNES,
    OTHER_MARINE_CODES,
    RELEASE_RE,
    STATUS_ESTIMATED,
    STATUS_IMPUTED,
    release_key,
)

QUANTITY_FILE = "Capture_Quantity.csv"
SPECIES_FILE = "CL_FI_SPECIES_GROUPS.csv"
AREAS_FILE = "CL_FI_WATERAREA_GROUPS.csv"
COUNTRIES_FILE = "CL_FI_COUNTRY_GROUPS.csv"
QUANTITY_HEADER = ("COUNTRY.UN_CODE", "SPECIES.ALPHA_3_CODE", "AREA.CODE", "MEASURE", "PERIOD",
                   "VALUE", "STATUS")
AREA_HEADER = ("obs_year", "fao_area", "catch_t", "imputed_t", "estimated_t")
COUNTRY_HEADER = ("obs_year", "country_un", "country_iso3", "country_name_en", "catch_t", "imputed_t",
                  "estimated_t")
STOCK_HEADER = ("obs_year", "sustainable_pct", "method", "source_edition", "source_url", "quote")
STOCK_METHODS = ("FAO_1974_SERIES", "FAO_2026_METHOD")
STOCK_URL_RE = re.compile(r"https://www\.fao\.org/3/[a-z0-9]+/online/[A-Za-z0-9/._-]+\.html")
MAX_ZIP_MEMBER = 200_000_000


class FisheriesContractError(ValueError):
    """Dado fora do contrato esperado (cabecalho, codigos, faixas, proveniencia)."""


@dataclass(frozen=True)
class AreaRow:
    year: int
    area: str
    catch_t: float
    imputed_t: float
    estimated_t: float


@dataclass(frozen=True)
class CountryRow:
    year: int
    un_code: str
    iso3: str
    name: str
    catch_t: float
    imputed_t: float
    estimated_t: float


@dataclass(frozen=True)
class Aggregate:
    areas: tuple[AreaRow, ...]
    countries: tuple[CountryRow, ...]

    @property
    def first_year(self) -> int:
        return min(r.year for r in self.areas)

    @property
    def last_year(self) -> int:
        return max(r.year for r in self.areas)


@dataclass(frozen=True)
class StockRow:
    year: int
    sustainable_pct: float
    method: str
    edition: str
    url: str
    quote: str


# --- indice de edicoes -------------------------------------------------------------------------

def parse_release_index(body: bytes) -> list[str]:
    """Edicoes de captura listadas no indice do diretorio (ordem crescente)."""
    text = body.decode("utf-8", errors="replace")
    found = {f"{m.group(1)}.{m.group(2)}.{m.group(3)}" for m in RELEASE_RE.finditer(text)}
    if not found:
        raise FisheriesContractError("indice da FAO sem nenhum Capture_AAAA.N.N.zip")
    return sorted(found, key=release_key)


# --- zip da FAO --------------------------------------------------------------------------------

def _rows(zf: zipfile.ZipFile, name: str) -> csv.DictReader:
    try:
        info = zf.getinfo(name)
    except KeyError:
        raise FisheriesContractError(f"zip da FAO sem {name}") from None
    if info.file_size > MAX_ZIP_MEMBER:
        raise FisheriesContractError(f"{name} maior que o teto")
    return csv.DictReader(io.TextIOWrapper(zf.open(info), encoding="utf-8-sig", newline=""))


def _num(raw: str, what: str) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise FisheriesContractError(f"{what}: valor nao numerico") from None
    if not value >= 0 or value != value or value == float("inf"):
        raise FisheriesContractError(f"{what}: valor fora da faixa")
    return value


def aggregate_zip(body: bytes) -> Aggregate:
    """Soma captura marinha de animais aquaticos por (ano, area) e por pais no ultimo ano."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(body))
    except zipfile.BadZipFile:
        raise FisheriesContractError("arquivo da FAO nao e um zip valido") from None
    with zf:
        species = {r["3A_Code"]: r["Yearbook_Group_En"] for r in _rows(zf, SPECIES_FILE)}
        if AQUATIC_ANIMALS not in set(species.values()):
            raise FisheriesContractError("grupo 'Aquatic animals' ausente da lista de especies")
        areas = {r["Code"]: r["InlandMarine_Group_En"] for r in _rows(zf, AREAS_FILE)}
        for code in MARINE_AREAS:
            if areas.get(code) != "Marine areas":
                raise FisheriesContractError(f"area FAO {code} nao e marinha na tabela de codigos")
        for code in INLAND_AREAS:
            if areas.get(code) != "Inland waters":
                raise FisheriesContractError(f"area FAO {code} nao e continental na tabela de codigos")
        countries = {r["UN_Code"]: (r.get("ISO3_Code") or "", r.get("Name_En") or "")
                     for r in _rows(zf, COUNTRIES_FILE)}

        by_area: dict[tuple[int, str], list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
        by_country: dict[tuple[int, str], list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
        reader = _rows(zf, QUANTITY_FILE)
        if tuple(reader.fieldnames or ()) != QUANTITY_HEADER:
            raise FisheriesContractError(f"{QUANTITY_FILE}: cabecalho inesperado {reader.fieldnames}")
        n = 0
        for n, r in enumerate(reader, start=2):
            area = r["AREA.CODE"]
            if area not in MARINE_AREAS and area not in INLAND_AREAS and area not in OTHER_MARINE_CODES:
                raise FisheriesContractError(f"{QUANTITY_FILE} linha {n}: area desconhecida {area!r}")
            sp = r["SPECIES.ALPHA_3_CODE"]
            if sp not in species:
                raise FisheriesContractError(f"{QUANTITY_FILE} linha {n}: especie fora da lista {sp!r}")
            if r["MEASURE"] != MEASURE_TONNES or species[sp] != AQUATIC_ANIMALS:
                continue
            if area in OTHER_MARINE_CODES:
                raise FisheriesContractError(f"{QUANTITY_FILE} linha {n}: captura na area {area} (nao mapeada)")
            if area not in MARINE_AREAS:
                continue
            try:
                year = int(r["PERIOD"])
            except (TypeError, ValueError):
                raise FisheriesContractError(f"{QUANTITY_FILE} linha {n}: ano invalido") from None
            if year < FIRST_YEAR or year > 2100:
                raise FisheriesContractError(f"{QUANTITY_FILE} linha {n}: ano fora da faixa {year}")
            value = _num(r["VALUE"], f"{QUANTITY_FILE} linha {n}")
            status = r["STATUS"] or ""
            if not re.fullmatch(r"[A-Z]?", status):
                raise FisheriesContractError(f"{QUANTITY_FILE} linha {n}: flag invalida")
            for acc in (by_area[(year, area)], by_country[(year, r["COUNTRY.UN_CODE"])]):
                acc[0] += value
                if status == STATUS_IMPUTED:
                    acc[1] += value
                elif status == STATUS_ESTIMATED:
                    acc[2] += value
    if not by_area:
        raise FisheriesContractError("zip da FAO sem captura marinha de animais aquaticos")
    area_rows = tuple(AreaRow(y, a, round(v[0], 3), round(v[1], 3), round(v[2], 3))
                      for (y, a), v in sorted(by_area.items()))
    last = max(r.year for r in area_rows)
    if min(r.year for r in area_rows) != FIRST_YEAR:
        raise FisheriesContractError("serie da FAO nao comeca em 1950")
    country_rows = []
    for (y, un), v in sorted(by_country.items()):
        if y != last or v[0] <= 0:
            continue
        if not re.fullmatch(r"\d{3}", un) or un not in countries:
            raise FisheriesContractError(f"pais FAO desconhecido {un!r}")
        iso3, name = countries[un]
        country_rows.append(CountryRow(y, un, iso3, name, round(v[0], 3), round(v[1], 3), round(v[2], 3)))
    return Aggregate(area_rows, tuple(country_rows))


# --- agregado versionado (CSV) -------------------------------------------------------------------

def _fmt(v: float) -> str:
    return f"{v:.3f}"


def write_aggregate(agg: Aggregate, out_dir: Path) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    areas_path, countries_path = out_dir / "marine_area_year.csv", out_dir / "marine_country_latest.csv"
    with areas_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(AREA_HEADER)
        for r in agg.areas:
            w.writerow((r.year, r.area, _fmt(r.catch_t), _fmt(r.imputed_t), _fmt(r.estimated_t)))
    with countries_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(COUNTRY_HEADER)
        for c in agg.countries:
            w.writerow((c.year, c.un_code, c.iso3, c.name, _fmt(c.catch_t), _fmt(c.imputed_t),
                        _fmt(c.estimated_t)))
    return {"areas": areas_path, "countries": countries_path}


def _check_parts(total: float, imputed: float, estimated: float, what: str) -> None:
    if imputed + estimated > total + 0.01:
        raise FisheriesContractError(f"{what}: imputado + estimado maior que o total")


def read_aggregate(areas_csv: str, countries_csv: str) -> Aggregate:
    ra = csv.reader(io.StringIO(areas_csv))
    if tuple(next(ra, ())) != AREA_HEADER:
        raise FisheriesContractError("agregado por area: cabecalho inesperado")
    areas = []
    seen: set[tuple[int, str]] = set()
    for n, row in enumerate(ra, start=2):
        if len(row) != len(AREA_HEADER):
            raise FisheriesContractError(f"agregado por area linha {n}: colunas")
        year, area = int(row[0]), row[1]
        if area not in MARINE_AREAS or (year, area) in seen or year < FIRST_YEAR:
            raise FisheriesContractError(f"agregado por area linha {n}: chave invalida")
        seen.add((year, area))
        vals = [_num(v, f"agregado por area linha {n}") for v in row[2:]]
        _check_parts(*vals, what=f"agregado por area linha {n}")
        areas.append(AreaRow(year, area, *vals))
    if not areas:
        raise FisheriesContractError("agregado por area vazio")
    last = max(r.year for r in areas)
    rc = csv.reader(io.StringIO(countries_csv))
    if tuple(next(rc, ())) != COUNTRY_HEADER:
        raise FisheriesContractError("agregado por pais: cabecalho inesperado")
    countries = []
    for n, row in enumerate(rc, start=2):
        if len(row) != len(COUNTRY_HEADER):
            raise FisheriesContractError(f"agregado por pais linha {n}: colunas")
        if int(row[0]) != last or not re.fullmatch(r"\d{3}", row[1]) or not row[3]:
            raise FisheriesContractError(f"agregado por pais linha {n}: chave invalida")
        vals = [_num(v, f"agregado por pais linha {n}") for v in row[4:]]
        _check_parts(*vals, what=f"agregado por pais linha {n}")
        countries.append(CountryRow(int(row[0]), row[1], row[2], row[3], *vals))
    if len(countries) < 10:
        raise FisheriesContractError("agregado por pais com menos de 10 paises")
    return Aggregate(tuple(areas), tuple(countries))


# --- CSV curado de estoques (SOFIA) --------------------------------------------------------------

def parse_stock_csv(text: str) -> list[StockRow]:
    reader = csv.reader(io.StringIO(text))
    if tuple(next(reader, ())) != STOCK_HEADER:
        raise FisheriesContractError("CSV de estoques: cabecalho inesperado")
    out: list[StockRow] = []
    keys: set[tuple[int, str]] = set()
    for n, raw in enumerate(reader, start=2):
        if not raw:
            continue
        if len(raw) != len(STOCK_HEADER):
            raise FisheriesContractError(f"CSV de estoques linha {n}: {len(raw)} colunas")
        rec = dict(zip(STOCK_HEADER, (v.strip() for v in raw)))
        try:
            year = int(rec["obs_year"])
        except ValueError:
            raise FisheriesContractError(f"CSV de estoques linha {n}: ano invalido") from None
        pct_raw = rec["sustainable_pct"]
        if not re.fullmatch(r"\d{1,3}(\.\d)?", pct_raw) or not 0 <= float(pct_raw) <= 100:
            raise FisheriesContractError(f"CSV de estoques {year}: percentual invalido")
        if rec["method"] not in STOCK_METHODS:
            raise FisheriesContractError(f"CSV de estoques {year}: metodo invalido")
        m = re.fullmatch(r"SOFIA (20\d\d)", rec["source_edition"])
        if not m or int(m.group(1)) <= year or year < 1974:
            raise FisheriesContractError(f"CSV de estoques {year}: edicao SOFIA incoerente")
        if not STOCK_URL_RE.fullmatch(rec["source_url"]):
            raise FisheriesContractError(f"CSV de estoques {year}: URL fora do padrao fao.org/3/.../online/")
        quote = rec["quote"]
        if f"{pct_raw} percent" not in quote or str(year) not in quote or len(quote) > 400:
            raise FisheriesContractError(f"CSV de estoques {year}: o trecho nao contem '{pct_raw} percent' e o ano")
        if (year, rec["method"]) in keys:
            raise FisheriesContractError(f"CSV de estoques {year}: linha repetida")
        keys.add((year, rec["method"]))
        out.append(StockRow(year, float(pct_raw), rec["method"], rec["source_edition"], rec["source_url"], quote))
    if not out:
        raise FisheriesContractError("CSV de estoques sem linhas")
    return sorted(out, key=lambda r: (r.method, r.year))
