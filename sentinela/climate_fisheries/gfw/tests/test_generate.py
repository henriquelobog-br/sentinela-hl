"""Testes do gerador do mapa de pesca aparente (sem rede, sem os zips de 1,1 GB)."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import struct
import zipfile
import zlib
from pathlib import Path

import numpy as np
import pytest

from sentinela.climate_fisheries.gfw import generate as G
from sentinela.climate_fisheries.gfw import sources as S

YEAR = 2020


def make_zip(path: Path, rows_by_month: dict[int, list[tuple]], year: int = YEAR,
             header: tuple = S.EXPECTED_COLUMNS) -> Path:
    """rows: (lat, lon, geartype, fishing_hours) por mes."""
    with zipfile.ZipFile(path, "w") as z:
        for m, rows in rows_by_month.items():
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(header)
            for lat, lon, gear, fh in rows:
                w.writerow([f"{year}-{m:02d}-01", year, m, lat, lon, "BRA", gear, fh * 1.5, fh, 1])
            z.writestr(f"fleet-monthly-csvs-10-v3-{year}/{year}-{m:02d}.csv", buf.getvalue())
    return path


def full_year(extra: dict[int, list[tuple]] | None = None) -> dict[int, list[tuple]]:
    rows = {m: [(-0.1, -30.0, "trawlers", 1.0)] for m in range(1, 13)}
    for m, r in (extra or {}).items():
        rows[m] = rows[m] + r
    return rows


def pins_for(path: Path) -> dict:
    md5, sha, n = G.digests(path)
    return {"bytes": n, "md5": md5, "sha256": sha}


def png_chunks(data: bytes) -> dict[bytes, bytes]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    out, i = {}, 8
    while i < len(data):
        (n,) = struct.unpack(">I", data[i:i + 4])
        kind = data[i + 4:i + 8]
        out[kind] = out.get(kind, b"") + data[i + 8:i + 8 + n]
        i += 12 + n
    return out


# ------------------------------------------------------------ fontes


def test_sources_pins_cover_2013_2024_only():
    assert S.YEARS == tuple(range(2013, 2025))
    assert 2012 not in S.FILES
    for y, p in S.FILES.items():
        assert len(p["md5"]) == 32 and len(p["sha256"]) == 64 and p["bytes"] > 10_000_000
        assert S.file_name(y) == f"fleet-monthly-csvs-10-v3-{y}.zip"
    assert S.PROVISIONAL_YEARS == (2024,)


def test_citation_is_science_359():
    assert "359(6378)" in S.PAPER_CITATION and "904" in S.PAPER_CITATION
    assert "361" not in S.PAPER_CITATION
    assert S.PAPER_DOI == "10.1126/science.aao5646"
    assert S.DATASET_DOI == "10.5281/zenodo.14982712"
    assert "BY-NC" in S.LICENSE


def test_every_gear_maps_to_a_known_group():
    assert set(S.GEAR_GROUPS.values()) == set(S.GROUP_ORDER)
    assert S.GEAR_GROUPS["trawlers"] == "arrasto"
    assert S.GEAR_GROUPS["fishing"] == "nao_identificada"
    assert S.GEAR_GROUPS["squid_jigger"] == "pota"


def test_class_colors_lowest_faint_and_no_data_transparent():
    assert S.CLASS_COLORS[0][3] == 0
    assert S.CLASS_COLORS[1][3] <= 60
    alphas = [S.CLASS_COLORS[k][3] for k in range(1, 7)]
    assert alphas == sorted(alphas)
    assert len(S.CLASS_LABELS) == 6 and len(S.CLASS_LIMITS_H) == 5


# ------------------------------------------------------------ agregacao


def test_aggregate_sums_into_half_degree_cells(tmp_path):
    rows = full_year({
        1: [(10.0, 20.0, "drifting_longlines", 2.0), (10.4, 20.4, "drifting_longlines", 3.0),
            (10.5, 20.0, "seiners", 4.0), (-90.0, -180.0, "fishing", 0.5),
            (89.9, 179.9, "pole_and_line", 0.25), (0.0, 0.0, "trawlers", 0.0)],
    })
    z = make_zip(tmp_path / "a.zip", rows)
    agg = G.aggregate_zip(z, YEAR)
    assert agg.grid.shape == (360, 720)
    assert agg.months == set(range(1, 13))
    assert agg.rows == 12 + 6
    # 10.0 e 10.4 caem na mesma celula 0,5 grau (lat 10..10.5, lon 20..20.5); 10.5 na seguinte.
    assert agg.grid[200, 400] == pytest.approx(5.0)
    assert agg.grid[201, 400] == pytest.approx(4.0)
    assert agg.grid[0, 0] == pytest.approx(0.5)
    assert agg.grid[359, 719] == pytest.approx(0.25)
    # -0.1, -30.0 -> linha 179 (lat -0.5..0), coluna 300 (lon -30..-29.5)
    assert agg.grid[179, 300] == pytest.approx(12.0)
    assert agg.total == pytest.approx(12 + 5 + 4 + 0.5 + 0.25)
    assert agg.groups["arrasto"] == pytest.approx(12.0)
    assert agg.groups["espinhel_pelagico"] == pytest.approx(5.0)
    assert agg.groups["cerco"] == pytest.approx(4.0)
    assert agg.groups["linha"] == pytest.approx(0.25)
    assert agg.groups["nao_identificada"] == pytest.approx(0.5)
    assert sum(agg.groups.values()) == pytest.approx(agg.total)


@pytest.mark.parametrize("case", ["gear", "year", "negative", "header", "coord"])
def test_aggregate_rejects_bad_input(tmp_path, case):
    if case == "gear":
        z = make_zip(tmp_path / "z.zip", full_year({3: [(1.0, 1.0, "laser_boat", 1.0)]}))
    elif case == "year":
        z = make_zip(tmp_path / "z.zip", full_year(), year=YEAR + 1)
    elif case == "negative":
        z = make_zip(tmp_path / "z.zip", full_year({3: [(1.0, 1.0, "trawlers", -1.0)]}))
    elif case == "header":
        z = make_zip(tmp_path / "z.zip", full_year(), header=S.EXPECTED_COLUMNS[:-1] + ("other",))
    else:
        z = make_zip(tmp_path / "z.zip", full_year({3: [(95.0, 1.0, "trawlers", 1.0)]}))
    with pytest.raises(G.GfwError):
        G.aggregate_zip(z, YEAR)


def test_classify_thresholds_are_fixed():
    g = np.array([[0.0, 0.01, 9.99, 10.0, 99.9, 100.0, 1_000.0, 9_999.0, 10_000.0, 100_000.0, 5e6]])
    assert G.classify(g).tolist() == [[0, 1, 1, 2, 2, 3, 4, 4, 5, 6, 6]]


def test_reproject_places_cells_north_up():
    c = np.zeros((360, 720), dtype=np.uint8)
    c[200, 400] = 6  # lat 10..10.5, lon 20..20.5
    c[0:10, :] = 3  # perto do polo sul: fora do Mercator (> 85 S) em parte
    m = G.reproject_classes(c, 1440)
    assert m.shape == (1440, 1440)
    rows, cols = np.nonzero(m == 6)
    assert rows.size > 0
    lat = G.mercator_latitudes(1440, S.MERCATOR_MAX_LAT)
    lon = G.mercator_longitudes(1440)
    assert np.all((lat[rows] >= 10.0) & (lat[rows] < 10.5))
    assert np.all((lon[cols] >= 20.0) & (lon[cols] < 20.5))
    assert not np.any(m[:700] == 3)  # nada do polo sul na metade de cima


def test_concentration_cells():
    g = np.array([[60.0, 30.0, 10.0, 0.0]])
    assert G.concentration_cells(g, 0.5) == 1
    assert G.concentration_cells(g, 0.9) == 2
    assert G.concentration_cells(np.zeros((2, 2)), 0.5) == 0


# ------------------------------------------------------------ download fixado


def test_fetch_pinned_offline_and_hash_checks(tmp_path):
    z = make_zip(tmp_path / S.file_name(YEAR), full_year())
    good = {YEAR: pins_for(z)}
    assert G.fetch_pinned(YEAR, tmp_path, offline=True, files=good) == z
    for key, bad in (("bytes", 1), ("md5", "0" * 32), ("sha256", "0" * 64)):
        pins = {YEAR: {**good[YEAR], key: bad}}
        with pytest.raises(G.GfwError):
            G.fetch_pinned(YEAR, tmp_path, offline=True, files=pins)
    with pytest.raises(G.GfwError, match="offline"):
        G.fetch_pinned(YEAR, tmp_path / "vazio", offline=True, files=good)


def test_fetch_sends_user_agent(tmp_path, monkeypatch):
    z = make_zip(tmp_path / "src.zip", full_year())
    data = z.read_bytes()
    seen = {}

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        seen["ua"] = req.get_header("User-agent")
        seen["url"] = req.full_url
        return Resp(data)

    monkeypatch.setattr(G.urllib.request, "urlopen", fake_urlopen)
    cache = tmp_path / "cache"
    out = G.fetch_pinned(YEAR, cache, files={YEAR: pins_for(z)})
    assert out.read_bytes() == data
    assert seen["ua"] == S.USER_AGENT and seen["ua"].startswith("Mozilla/5.0")
    assert seen["url"] == S.FILE_URL_TEMPLATE.format(name=S.file_name(YEAR))
    assert not list(cache.glob("*.part"))


# ------------------------------------------------------------ ponta a ponta


def test_build_end_to_end_offline(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    pins = {}
    for y, extra in ((2023, 0.0), (2024, 50_000.0)):
        rows = {m: [(-0.1, -30.0, "trawlers", 1.0), (35.0, 125.0, "fishing", extra / 12 or 0.5)]
                for m in range(1, 13)}
        z = make_zip(cache / S.file_name(y), rows, year=y)
        pins[y] = pins_for(z)
    out = tmp_path / "out"
    meta = G.build(out, cache, offline=True, years=(2023, 2024), files=pins, size=96)
    assert meta["schema"] == "sentinela.gfw-effort-map.v1"
    assert [e["year"] for e in meta["years"]] == [2023, 2024]
    on_disk = json.loads((out / S.METADATA_NAME).read_text(encoding="utf-8"))
    assert on_disk == meta
    e23, e24 = meta["years"]
    assert e23["fishing_hours"] == pytest.approx(18.0)
    assert e24["fishing_hours"] == pytest.approx(50_012.0)
    assert e23["provisional"] is False and e24["provisional"] is True
    assert e24["class_cell_counts"]["2"] == 1 and e24["class_cell_counts"]["5"] == 1
    assert sum(e24["gear_share_pct"].values()) == pytest.approx(100.0, abs=0.2)
    assert e24["source"]["sha256"] == pins[2024]["sha256"]
    assert "359(6378)" in meta["source"]["paper_citation"]
    for e in meta["years"]:
        png = (out / e["file"]).read_bytes()
        assert hashlib.sha256(png).hexdigest() == e["sha256"]
        ch = png_chunks(png)
        w, h, depth, ctype = struct.unpack(">IIBB", ch[b"IHDR"][:10])
        assert (w, h, ctype) == (96, 96, 3)
        assert ch[b"tRNS"][0] == 0  # indice 0 (sem pesca) transparente
        assert len(zlib.decompress(ch[b"IDAT"])) > 0


def test_build_rejects_incomplete_months(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    rows = {m: [(-0.1, -30.0, "trawlers", 1.0)] for m in range(1, 12)}
    z = make_zip(cache / S.file_name(YEAR), rows)
    with pytest.raises(G.GfwError, match="meses"):
        G.build(tmp_path / "o", cache, offline=True, years=(YEAR,), files={YEAR: pins_for(z)}, size=32)


def test_main_returns_2_on_error(tmp_path, capsys):
    rc = G.main(["--out", str(tmp_path / "o"), "--cache", str(tmp_path / "c"), "--offline"])
    assert rc == 2
    assert "erro:" in capsys.readouterr().err
