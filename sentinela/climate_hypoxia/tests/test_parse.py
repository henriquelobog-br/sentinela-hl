"""Leitores estritos: GRIIDC (xlsx CC0) e CSV curado dos comunicados NOAA."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import date
from pathlib import Path

import pytest

from sentinela.climate_hypoxia.parse import HypoxiaContractError, parse_file_list, parse_griidc_xlsx, parse_noaa_csv
from sentinela.climate_hypoxia.sources import GRIIDC_KNOWN_FILE_ID, sq_mi_to_km2

FIX = Path(__file__).resolve().parent / "fixtures"
XLSX = (FIX / "griidc_O2_area_R4.x264.000-0032.xlsx").read_bytes()
LISTING = (FIX / "griidc_file_list_18944.json").read_bytes()
CSV_PATH = Path(__file__).resolve().parents[1] / "data" / "gulf_noaa_releases.csv"
TODAY = date(2026, 12, 15)


def _mutate_sheet(old: bytes, new: bytes) -> bytes:
    src = zipfile.ZipFile(io.BytesIO(XLSX))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename in ("xl/worksheets/sheet1.xml", "xl/sharedStrings.xml"):
                data = data.replace(old, new)
            dst.writestr(item, data)
    return buf.getvalue()


def test_file_list_gives_known_id():
    assert parse_file_list(LISTING) == GRIIDC_KNOWN_FILE_ID


@pytest.mark.parametrize("body", [b"not json", b"{}", json.dumps([{"name": "x.xlsx", "isDirectory": False, "fileId": 1}]).encode(),
                                  json.dumps([{"name": "R4.x264.000-0032_O2 area.xlsx", "isDirectory": False, "fileId": "1"}]).encode()])
def test_file_list_rejects_out_of_contract(body):
    with pytest.raises(HypoxiaContractError):
        parse_file_list(body)


def test_griidc_xlsx_real_file():
    rows = parse_griidc_xlsx(XLSX)
    assert len(rows) == 29 and rows[0].year == 1985 and rows[-1].year == 2014
    assert 1989 not in {r.year for r in rows}
    by = {r.year: r.area_km2 for r in rows}
    # Valores conferidos no arquivo CC0 baixado em 15/12/2026.
    assert by[1985] == 9774 and by[1988] == 40 and by[2002] == 22000 and by[2014] == 13080
    assert rows[0].mapping_dates == "7/15 - 7/20"


def test_griidc_rejects_changed_header():
    with pytest.raises(HypoxiaContractError, match="cabecalho"):
        parse_griidc_xlsx(_mutate_sheet(b"<t>area (km</t>", b"<t>area (mi</t>"))


def test_griidc_rejects_dtd():
    with pytest.raises(HypoxiaContractError, match="DTD"):
        parse_griidc_xlsx(_mutate_sheet(b"<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>",
                                        b"<?xml version=\"1.0\"?><!DOCTYPE x [<!ENTITY a \"b\">]>"))


def test_griidc_rejects_not_zip():
    with pytest.raises(HypoxiaContractError):
        parse_griidc_xlsx(b"PK-not-really")


def test_noaa_csv_real_file():
    rows = parse_noaa_csv(CSV_PATH.read_text(encoding="utf-8"), today=TODAY)
    years = [r.year for r in rows]
    assert years == [2015, 2017, 2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025, 2026]
    by = {r.year: r for r in rows}
    assert by[2018].published_unit == "km2" and by[2018].area_km2 == 7040 and not by[2018].km2_converted
    assert by[2024].published_value == 6705 and by[2024].area_km2 == 17366 and by[2024].km2_converted
    assert by[2026].note and "Bertha" in by[2026].note
    for r in rows:
        if r.published_unit == "sq_mi":
            assert r.area_km2 == sq_mi_to_km2(r.published_value)
        assert r.url.startswith("https://www.noaa.gov/")


def _csv_with(line_old: str, line_new: str) -> str:
    text = CSV_PATH.read_text(encoding="utf-8")
    assert line_old in text
    return text.replace(line_old, line_new)


@pytest.mark.parametrize("old,new,match", [
    ("2024,6705,sq_mi,17366", "2024,6705,sq_mi,17000", "conversao"),
    ("2024,6705,sq_mi,17366", "2024,6706,sq_mi,17368", "trecho"),
    ("2024,6705,sq_mi,17366,true", "2024,6705,km2,17366,false", "km2 publicado"),
    ("2025,4402", "2016,4402", "ano nao permitido"),
    ("https://www.noaa.gov/news-release/gulf-of-america-dead-zone-below-average-scientists-find",
     "https://gulfhypoxia.net/x", "URL"),
    ("2025-07-31", "2024-07-31", "data"),
])
def test_noaa_csv_rejects_bad_rows(old, new, match):
    with pytest.raises(HypoxiaContractError, match=match):
        parse_noaa_csv(_csv_with(old, new), today=TODAY)


def test_noaa_csv_rejects_future_year():
    with pytest.raises(HypoxiaContractError):
        parse_noaa_csv(CSV_PATH.read_text(encoding="utf-8"), today=date(2025, 12, 1))


def test_noaa_csv_rejects_duplicate_year():
    text = CSV_PATH.read_text(encoding="utf-8")
    last = text.strip().splitlines()[-1]
    with pytest.raises(HypoxiaContractError, match="ordem"):
        parse_noaa_csv(text + last + "\n", today=TODAY)
