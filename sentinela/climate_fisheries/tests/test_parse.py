"""Contrato do zip da FAO, do indice de edicoes, do agregado versionado e do CSV de estoques."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from sentinela.climate_fisheries.parse import (
    FisheriesContractError,
    aggregate_zip,
    parse_release_index,
    parse_stock_csv,
    read_aggregate,
    write_aggregate,
)
from sentinela.climate_fisheries.sources import PINNED_RELEASE, release_key, release_url
from sentinela.climate_fisheries.tests.synthetic import build_zip, quantity_rows
from sentinela.climate_fisheries.vendored import load_vendored, vendored_dir

DATA = Path(__file__).resolve().parents[1] / "data"
INDEX = b"""<tr><td><a href="Aquaculture_2026.1.0.zip">Aquaculture_2026.1.0.zip</a></td></tr>
<tr><td><a href="Capture_2024.1.0.zip">Capture_2024.1.0.zip</a></td></tr>
<tr><td><a href="Capture_2025.1.0.zip">Capture_2025.1.0.zip</a></td></tr>
<tr><td><a href="Capture_2026.1.0.zip">Capture_2026.1.0.zip</a></td></tr>
<tr><td><a href="Capture_2022.1.1.zip">Capture_2022.1.1.zip</a></td></tr>"""


def test_release_index_picks_capture_only_sorted():
    assert parse_release_index(INDEX) == ["2022.1.1", "2024.1.0", "2025.1.0", "2026.1.0"]
    assert parse_release_index(INDEX + b'<a href="Capture_2026.10.0.zip">')[-1] == "2026.10.0"
    with pytest.raises(FisheriesContractError):
        parse_release_index(b"<html>Aquaculture_2026.1.0.zip</html>")


def test_release_helpers():
    assert release_url("2026.1.0") == "https://www.fao.org/fishery/static/Data/Capture_2026.1.0.zip"
    assert release_key("2027.1.0") > release_key("2026.1.0")
    for bad in ("2026.1", "../x", "2026.1.0/../a", ""):
        with pytest.raises(ValueError):
            release_url(bad)


def test_aggregate_keeps_only_marine_aquatic_animals_in_tonnes():
    agg = aggregate_zip(build_zip())
    assert (agg.first_year, agg.last_year) == (1950, 1952)
    by = {(r.year, r.area): r for r in agg.areas}
    assert by[(1950, "27")].catch_t == sum(1000.0 * (i + 1) for i in range(12))  # sem alga nem Q_no_1
    assert by[(1950, "37")].imputed_t == 50.0 and by[(1950, "61")].estimated_t == 400.0
    assert (1950, "04") not in by and (1952, "48") in by and (1950, "48") not in by
    assert {c.year for c in agg.countries} == {1952}
    c101 = next(c for c in agg.countries if c.un_code == "101")
    assert c101.catch_t == 2000.0 + 400.0 + 300.0 and c101.estimated_t == 400.0 and c101.iso3 == "CBX"


def test_aggregate_rejects_contract_breaks():
    rows = quantity_rows()
    with pytest.raises(FisheriesContractError, match="area desconhecida"):
        aggregate_zip(build_zip(rows + [("100", "FIS", "42", "Q_tlw", 1950, 1.0, "A")]))
    with pytest.raises(FisheriesContractError, match="especie fora"):
        aggregate_zip(build_zip(rows + [("100", "ZZZ", "27", "Q_tlw", 1950, 1.0, "A")]))
    with pytest.raises(FisheriesContractError, match="nao mapeada"):
        aggregate_zip(build_zip(rows + [("100", "FIS", "98", "Q_tlw", 1950, 1.0, "A")]))
    with pytest.raises(FisheriesContractError, match="nao numerico"):
        aggregate_zip(build_zip(rows + [("100", "FIS", "27", "Q_tlw", 1950, "x", "A")]))
    with pytest.raises(FisheriesContractError, match="fora da faixa"):
        aggregate_zip(build_zip(rows + [("100", "FIS", "27", "Q_tlw", 1950, -5, "A")]))
    with pytest.raises(FisheriesContractError, match="nao e marinha"):
        aggregate_zip(build_zip(area_override={"37": "Inland waters"}))
    with pytest.raises(FisheriesContractError, match="cabecalho"):
        aggregate_zip(build_zip(header=["COUNTRY.UN_CODE", "SPECIES.ALPHA_3_CODE", "AREA.CODE", "MEASURE",
                                        "PERIOD", "VALUE", "FLAG"]))
    with pytest.raises(FisheriesContractError, match="1950"):
        aggregate_zip(build_zip([r for r in rows if r[4] != 1950]))
    with pytest.raises(FisheriesContractError, match="zip"):
        aggregate_zip(b"not a zip")


def test_aggregate_roundtrip_csv(tmp_path):
    agg = aggregate_zip(build_zip())
    paths = write_aggregate(agg, tmp_path)
    back = read_aggregate(paths["areas"].read_text(), paths["countries"].read_text())
    assert back == agg


def test_vendored_matches_real_fao_numbers():
    v = load_vendored()
    assert v.release == PINNED_RELEASE
    agg = v.aggregate
    assert (agg.first_year, agg.last_year) == (1950, 2024)
    world: dict[int, float] = {}
    for r in agg.areas:
        world[r.year] = world.get(r.year, 0.0) + r.catch_t
    assert round(world[1950]) == 16_798_054
    assert max(world, key=world.get) == 1996 and round(world[1996]) == 86_356_609
    assert round(world[2024]) == 79_619_644
    china = next(c for c in agg.countries if c.iso3 == "CHN")
    assert round(china.catch_t) == 11_780_472


def test_vendored_tamper_is_detected(tmp_path):
    src = vendored_dir()
    dst = tmp_path / "v"
    shutil.copytree(src, dst)
    p = dst / "marine_area_year.csv"
    p.write_text(p.read_text().replace("\n1950,", "\n1950,", 1) + "2024,99,1.000,0.000,0.000\n")
    with pytest.raises(FisheriesContractError, match="alterado"):
        load_vendored(dst)
    shutil.rmtree(dst)
    shutil.copytree(src, dst)
    meta = json.loads((dst / "PROVENIENCIA.json").read_text())
    meta["zip_sha256"] = "0" * 64
    (dst / "PROVENIENCIA.json").write_text(json.dumps(meta))
    with pytest.raises(FisheriesContractError, match="pino"):
        load_vendored(dst)


def test_vendored_provenance_records_license_and_attribution():
    meta = json.loads((vendored_dir() / "PROVENIENCIA.json").read_text())
    assert meta["license"] == "CC-BY-4.0"
    assert meta["terms_url"] == "https://www.fao.org/contact-us/terms/db-terms-of-use/en"
    assert meta["attribution"].startswith("FAO. 2026. FishStat: Global capture production 1950-2024.")
    assert meta["attribution"].endswith("Licence: CC-BY-4.0.")


STOCK = (DATA / "fao_stock_status.csv").read_text(encoding="utf-8")
HEAD = "obs_year,sustainable_pct,method,source_edition,source_url,quote\n"
URL = "https://www.fao.org/3/cd0683en/online/sofia/2024/status-of-fishery-resources.html"


def test_stock_csv_real_file():
    rows = parse_stock_csv(STOCK)
    pts = {(r.year, r.method): r.sustainable_pct for r in rows}
    assert pts == {
        (1974, "FAO_1974_SERIES"): 90.0, (2017, "FAO_1974_SERIES"): 65.8, (2019, "FAO_1974_SERIES"): 64.6,
        (2021, "FAO_1974_SERIES"): 62.3, (2021, "FAO_2026_METHOD"): 64.5, (2023, "FAO_2026_METHOD"): 62.4,
    }
    assert all(r.url.startswith("https://www.fao.org/3/") for r in rows)


@pytest.mark.parametrize("line,msg", [
    (f'2021,62.3,FAO_1974_SERIES,SOFIA 2024,{URL},"decreased to 62.4 percent in 2021"', "trecho"),
    (f'2021,62.3,FAO_1974_SERIES,SOFIA 2024,{URL},"decreased to 62.3 percent in 2019"', "trecho"),
    (f'2021,62.3,FAO_1974_SERIES,SOFIA 2021,{URL},"62.3 percent in 2021"', "edicao"),
    (f'2021,62.3,OWID,SOFIA 2024,{URL},"62.3 percent in 2021"', "metodo"),
    ('2021,62.3,FAO_1974_SERIES,SOFIA 2024,https://ourworldindata.org/x.html,"62.3 percent in 2021"', "URL"),
    (f'2021,162.3,FAO_1974_SERIES,SOFIA 2024,{URL},"162.3 percent in 2021"', "percentual"),
    (f'1973,90,FAO_1974_SERIES,SOFIA 2024,{URL},"90 percent in 1973"', "edicao"),
])
def test_stock_csv_rejects(line, msg):
    with pytest.raises(FisheriesContractError, match=msg):
        parse_stock_csv(HEAD + line + "\n")


def test_stock_csv_rejects_duplicates_and_empty():
    line = f'2021,62.3,FAO_1974_SERIES,SOFIA 2024,{URL},"62.3 percent in 2021"\n'
    with pytest.raises(FisheriesContractError, match="repetida"):
        parse_stock_csv(HEAD + line + line)
    with pytest.raises(FisheriesContractError, match="sem linhas"):
        parse_stock_csv(HEAD)
