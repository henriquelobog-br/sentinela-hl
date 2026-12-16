"""Testes do gerador do mapa de OMZ (sem rede, sem o NetCDF de 71 MB)."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np
import pytest

from sentinela.climate_hypoxia.omz import generate as G
from sentinela.climate_hypoxia.omz import sources as S


def test_classify_thresholds():
    m = np.array([[np.nan, 0.0, 19.99, 20.0, 59.99, 60.0, 300.0]])
    c = G.classify(m)
    assert c.tolist() == [[0, 3, 3, 2, 2, 1, 1]]


def test_mercator_latitudes_symmetry_and_limits():
    n = 1440
    lat = G.mercator_latitudes(n)
    assert lat[0] > 84.9 and lat[-1] < -84.9
    assert np.allclose(lat, -lat[::-1], atol=1e-9)
    assert np.all(np.diff(lat) < 0)
    lon = G.mercator_longitudes(n)
    assert lon[0] == pytest.approx(-180 + 180 / n)
    assert lon[-1] == pytest.approx(180 - 180 / n)


def test_mercator_row_for_known_latitude():
    # Em Mercator, a latitude 60 fica a y = ln(tan(75°)) do equador; o mundo vai de -pi a pi.
    n = 3600
    lat = G.mercator_latitudes(n)
    ymax = np.pi  # pois lat_max = 85.0511... => ymax = pi
    y60 = np.log(np.tan(np.pi / 4 + np.deg2rad(60) / 2))
    row = int((ymax - y60) / (2 * ymax) * n)
    assert abs(lat[row] - 60.0) < 0.1


def test_reproject_places_cells_correctly():
    classes = np.zeros((180, 360), dtype=np.uint8)
    classes[:] = 1
    # celula que contem lat 0..1, lon 0..1 -> j=90, i=180
    classes[90, 180] = 3
    # celula lat -60..-59, lon -120..-119 -> j=30, i=60
    classes[30, 60] = 2
    n = 720
    out = G.reproject_classes(classes, n)
    lat = G.mercator_latitudes(n)
    lon = G.mercator_longitudes(n)
    r = int(np.argmin(np.abs(lat - 0.5)))
    c = int(np.argmin(np.abs(lon - 0.5)))
    assert out[r, c] == 3
    r2 = int(np.argmin(np.abs(lat + 59.5)))
    c2 = int(np.argmin(np.abs(lon + 119.5)))
    assert out[r2, c2] == 2
    # norte fica em cima: a linha da latitude -59.5 esta abaixo da linha do equador
    assert r2 > n // 2


def test_reproject_is_not_equirectangular():
    # Se a reprojecao fosse linear em latitude, a linha central da metade norte cairia em ~42.5 graus.
    n = 1440
    lat = G.mercator_latitudes(n)
    assert lat[n // 4] > 65.0


def _decode_indexed_png(b: bytes):
    assert b[:8] == b"\x89PNG\r\n\x1a\n"
    pos = 8
    chunks = {}
    idat = b""
    while pos < len(b):
        (ln,) = struct.unpack(">I", b[pos:pos + 4])
        kind = b[pos + 4:pos + 8]
        data = b[pos + 8:pos + 8 + ln]
        (crc,) = struct.unpack(">I", b[pos + 8 + ln:pos + 12 + ln])
        assert crc == zlib.crc32(kind + data) & 0xFFFFFFFF
        if kind == b"IDAT":
            idat += data
        else:
            chunks[kind] = data
        pos += 12 + ln
    w, h, depth, ctype = struct.unpack(">IIBB", chunks[b"IHDR"][:10])
    assert (depth, ctype) == (8, 3)
    raw = zlib.decompress(idat)
    rows = []
    for r in range(h):
        s = r * (w + 1)
        assert raw[s] == 0
        rows.append(list(raw[s + 1:s + 1 + w]))
    return w, h, chunks[b"PLTE"], chunks[b"tRNS"], rows


def test_indexed_png_roundtrip_and_determinism():
    idx = np.array([[0, 1, 2, 3], [3, 2, 1, 0]], dtype=np.uint8)
    png = G.write_indexed_png(idx, S.CLASS_COLORS)
    assert png == G.write_indexed_png(idx, S.CLASS_COLORS)
    w, h, plte, trns, rows = _decode_indexed_png(png)
    assert (w, h) == (4, 2)
    assert rows == idx.tolist()
    assert trns[0] == 0
    assert tuple(plte[6:9]) == S.CLASS_COLORS[2][:3]


def test_fetch_pinned_detects_mismatch(tmp_path: Path):
    p = tmp_path / "x.bin"
    p.write_bytes(b"abc")
    with pytest.raises(G.OmzError):
        G.fetch_pinned("https://example.invalid/x", p, "0" * 64, offline=True)
    good = G.sha256_bytes(b"abc")
    assert G.fetch_pinned("https://example.invalid/x", p, good, offline=True) == b"abc"


def test_fetch_pinned_offline_missing(tmp_path: Path):
    with pytest.raises(G.OmzError):
        G.fetch_pinned("https://example.invalid/x", tmp_path / "none", "0" * 64, offline=True)


def _tiff_rgb(rgb: np.ndarray, compression: int = 1) -> bytes:
    h, w, _ = rgb.shape
    data = rgb.astype(np.uint8).tobytes()
    if compression == 5:
        data = _lzw_encode(data)
    entries = []
    extra = b""
    ifd_size = 2 + 12 * 10 + 4
    data_off = 8 + ifd_size
    bps_off = data_off + len(data)
    tags = [
        (256, 4, 1, w), (257, 4, 1, h), (258, 3, 3, bps_off), (259, 3, 1, compression),
        (262, 3, 1, 2), (273, 4, 1, data_off), (277, 3, 1, 3), (278, 4, 1, h),
        (279, 4, 1, len(data)), (284, 3, 1, 1),
    ]
    for tag, typ, n, val in tags:
        if typ == 3 and n == 1:
            entries.append(struct.pack("<HHII", tag, typ, n, val))
        elif typ == 3:
            entries.append(struct.pack("<HHI", tag, typ, n) + struct.pack("<I", val))
        else:
            entries.append(struct.pack("<HHII", tag, typ, n, val))
    extra = struct.pack("<HHH", 8, 8, 8)
    return (b"II" + struct.pack("<HI", 42, 8) + struct.pack("<H", len(tags)) + b"".join(entries)
            + struct.pack("<I", 0) + data + extra)


def _lzw_encode(data: bytes) -> bytes:
    # Codificador LZW simples para TIFF (MSB first, early change), suficiente para teste.
    out = bytearray()
    acc = 0
    nbits = 0

    def put(code: int, width: int) -> None:
        nonlocal acc, nbits
        acc = (acc << width) | code
        nbits += width
        while nbits >= 8:
            nbits -= 8
            out.append((acc >> nbits) & 0xFF)

    table = {bytes([i]): i for i in range(256)}
    nxt = 258
    width = 9
    put(256, width)
    w = b""
    for ch in data:
        wc = w + bytes([ch])
        if wc in table:
            w = wc
            continue
        put(table[w], width)
        table[wc] = nxt
        nxt += 1
        if nxt + 1 >= (1 << width) and width < 12:
            width += 1
        w = bytes([ch])
    if w:
        put(table[w], width)
    put(257, width)
    if nbits:
        out.append((acc << (8 - nbits)) & 0xFF)
    return bytes(out)


def test_tiff_reader_uncompressed_and_lzw():
    rng = np.random.default_rng(3)
    rgb = rng.integers(0, 256, size=(7, 11, 3), dtype=np.uint8)
    assert np.array_equal(G.read_tiff_rgb(_tiff_rgb(rgb, 1)), rgb)
    assert np.array_equal(G.read_tiff_rgb(_tiff_rgb(rgb, 5)), rgb)


def test_basemap_reproject_shape_and_orientation():
    # metade norte vermelha, metade sul azul
    rgb = np.zeros((180, 360, 3), dtype=np.uint8)
    rgb[:90] = (200, 0, 0)
    rgb[90:] = (0, 0, 200)
    out = G.reproject_basemap(rgb, 64, saturation=1.0, contrast=1.0)
    assert out.shape == (64, 64, 3)
    assert out[2, 10, 0] > out[2, 10, 2]
    assert out[-3, 10, 2] > out[-3, 10, 0]
