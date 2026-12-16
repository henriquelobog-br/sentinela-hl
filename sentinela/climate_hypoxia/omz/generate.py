"""Gera os arquivos estaticos do mapa global de OMZ (WOA23) para o site SentinelaHub.

Uso (manual), a partir da raiz do repositorio:

    python -m sentinela.climate_hypoxia.omz.generate --out /tmp/omz --cache /tmp/omz-cache

Passos:
1. Baixa (ou reutiliza do cache) woa23_all_o00_01.nc e HYP_50M_SR_W.zip e confere o sha256 fixo.
2. Calcula o menor O2 (o_an, umol/kg) entre 0 e 1000 m em cada celula de 1 grau e classifica:
   1 = >= 60; 2 = 20 a < 60; 3 = < 20; 0 = terra/sem dado.
3. Reprojeta as classes (vizinho mais proximo) para Web Mercator (EPSG:3857), numa imagem
   quadrada que cobre lon [-180, 180] e lat [-85.0511, 85.0511], para o Leaflet (ImageOverlay).
4. Reprojeta a base Natural Earth (relevo colorido) para a mesma projecao e grava WebP (ffmpeg).
5. Grava omz-overlay.png, omz-basemap.webp e omz-map.json (legenda, proveniencia, sha256).

Nao acessa o Supabase e nao usa nenhuma chave.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import struct
import subprocess
import sys
import urllib.request
import zipfile
import zlib
from pathlib import Path

import numpy as np

from . import sources as S


class OmzError(RuntimeError):
    pass


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def fetch_pinned(url: str, dest: Path, sha256: str, offline: bool = False) -> bytes:
    if not dest.exists():
        if offline:
            raise OmzError(f"{dest.name} nao esta no cache e --offline foi pedido")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        with urllib.request.urlopen(url, timeout=300) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        tmp.replace(dest)
    body = dest.read_bytes()
    got = sha256_bytes(body)
    if got != sha256:
        raise OmzError(f"sha256 de {dest.name} diferente do fixado: {got} != {sha256}")
    return body


# ---------------------------------------------------------------- dados WOA


def min_oxygen_0_1000(path: Path) -> tuple[np.ndarray, dict]:
    import netCDF4

    ds = netCDF4.Dataset(str(path))
    try:
        units = getattr(ds.variables["o_an"], "units", "")
        if units != "micromoles_per_kilogram":
            raise OmzError(f"unidade inesperada de o_an: {units!r}")
        depth = np.asarray(ds.variables["depth"][:], dtype="f8")
        lat = np.asarray(ds.variables["lat"][:], dtype="f8")
        lon = np.asarray(ds.variables["lon"][:], dtype="f8")
        o = ds.variables["o_an"][0]
        o = np.ma.filled(o.astype("f8"), np.nan)
        meta = {
            "title": getattr(ds, "title", ""),
            "date_modified": getattr(ds, "date_modified", "").strip(),
        }
    finally:
        ds.close()
    if o.shape != (len(depth), 180, 360):
        raise OmzError(f"forma inesperada de o_an: {o.shape}")
    if not (np.all(np.diff(lat) > 0) and np.all(np.diff(lon) > 0)):
        raise OmzError("lat/lon fora da ordem crescente esperada")
    k = np.where(depth <= S.DEPTH_MAX_M)[0]
    sub = o[k]
    m = np.min(np.where(np.isfinite(sub), sub, np.inf), axis=0)
    m[~np.isfinite(m)] = np.nan
    return m, meta


def classify(m: np.ndarray) -> np.ndarray:
    c = np.zeros(m.shape, dtype=np.uint8)
    v = np.isfinite(m)
    c[v] = 1
    c[v & (m < S.THRESHOLD_HYPOXIC)] = 2
    c[v & (m < S.THRESHOLD_SUBOXIC)] = 3
    return c


# ---------------------------------------------------------------- projecao


def mercator_latitudes(n: int, lat_max: float = S.MERCATOR_MAX_LAT) -> np.ndarray:
    """Latitude do centro de cada linha (de cima para baixo) numa imagem Mercator n x n."""
    ymax = np.log(np.tan(np.pi / 4 + np.deg2rad(lat_max) / 2))
    y = ymax - (np.arange(n) + 0.5) * (2 * ymax / n)
    return np.rad2deg(2 * np.arctan(np.exp(y)) - np.pi / 2)


def mercator_longitudes(n: int) -> np.ndarray:
    return -180.0 + (np.arange(n) + 0.5) * (360.0 / n)


def reproject_classes(classes: np.ndarray, n: int) -> np.ndarray:
    """Vizinho mais proximo: grade 1 grau (lat crescente, centro em x.5) -> Mercator n x n."""
    lat = mercator_latitudes(n)
    lon = mercator_longitudes(n)
    j = np.clip(np.floor(lat + 90.0).astype(int), 0, classes.shape[0] - 1)
    i = np.clip(np.floor(lon + 180.0).astype(int), 0, classes.shape[1] - 1)
    return classes[j[:, None], i[None, :]]


# ---------------------------------------------------------------- PNG


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def write_indexed_png(idx: np.ndarray, palette: dict[int, tuple[int, int, int, int]]) -> bytes:
    """PNG indexado (8 bits) com transparencia (tRNS), deterministico."""
    h, w = idx.shape
    n = max(palette) + 1
    plte = b"".join(bytes(palette.get(k, (0, 0, 0, 0))[:3]) for k in range(n))
    trns = bytes(palette.get(k, (0, 0, 0, 0))[3] for k in range(n))
    raw = b"".join(b"\x00" + idx[r].astype(np.uint8).tobytes() for r in range(h))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 3, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"PLTE", plte)
            + _chunk(b"tRNS", trns) + _chunk(b"IDAT", zlib.compress(raw, 9)) + _chunk(b"IEND", b""))


def write_rgb_png(rgb: np.ndarray) -> bytes:
    h, w, _ = rgb.shape
    raw = b"".join(b"\x00" + rgb[r].astype(np.uint8).tobytes() for r in range(h))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", zlib.compress(raw, 9)) + _chunk(b"IEND", b""))


# ---------------------------------------------------------------- base Natural Earth


def read_tiff_rgb(body: bytes) -> np.ndarray:
    """Leitor minimo de TIFF RGB de 8 bits, strips, sem compressao ou LZW."""
    if body[:2] == b"II":
        e = "<"
    elif body[:2] == b"MM":
        e = ">"
    else:
        raise OmzError("TIFF: ordem de bytes desconhecida")
    magic, off = struct.unpack(e + "HI", body[2:8])
    if magic != 42:
        raise OmzError("TIFF: apenas TIFF classico e suportado")
    (count,) = struct.unpack(e + "H", body[off:off + 2])
    tags: dict[int, list[int]] = {}
    sizes = {1: 1, 2: 1, 3: 2, 4: 4}
    for t in range(count):
        p = off + 2 + t * 12
        tag, typ, n = struct.unpack(e + "HHI", body[p:p + 8])
        unit = sizes.get(typ)
        if unit is None:
            continue
        size = unit * n
        data_off = p + 8 if size <= 4 else struct.unpack(e + "I", body[p + 8:p + 12])[0]
        fmt = {1: "B", 2: "B", 3: "H", 4: "I"}[typ]
        tags[tag] = list(struct.unpack(e + fmt * n, body[data_off:data_off + size]))
    w = tags[256][0]
    h = tags[257][0]
    if tags.get(258) != [8, 8, 8] or tags.get(277, [1])[0] != 3:
        raise OmzError("TIFF: esperado RGB de 8 bits")
    if tags.get(284, [1])[0] != 1:
        raise OmzError("TIFF: esperado planar configuration 1")
    if 273 not in tags or 279 not in tags:
        raise OmzError("TIFF: esperado armazenamento em strips")
    comp = tags.get(259, [1])[0]
    predictor = tags.get(317, [1])[0]
    rps = tags.get(278, [h])[0]
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    row = 0
    for o, c in zip(tags[273], tags[279]):
        chunk = body[o:o + c]
        if comp == 1:
            part = chunk
        elif comp == 5:
            part = _lzw_decode(chunk)
        else:
            raise OmzError(f"TIFF: compressao {comp} nao suportada")
        rows = min(rps, h - row)
        a = np.frombuffer(part, dtype=np.uint8)[: rows * w * 3].reshape(rows, w, 3)
        if predictor == 2:
            a = (np.cumsum(a.astype(np.uint16), axis=1) % 256).astype(np.uint8)
        elif predictor != 1:
            raise OmzError(f"TIFF: predictor {predictor} nao suportado")
        arr[row:row + rows] = a
        row += rows
    if row != h:
        raise OmzError("TIFF: strips incompletos")
    return arr


def _lzw_decode(data: bytes) -> bytes:
    """LZW do TIFF (MSB first, 'early change')."""
    out = bytearray()
    table: list[bytes] = []

    def reset() -> None:
        nonlocal table
        table = [bytes([i]) for i in range(256)] + [b"", b""]

    reset()
    bitpos = 0
    width = 9
    prev: bytes | None = None
    total_bits = len(data) * 8
    while bitpos + width <= total_bits:
        byte = bitpos >> 3
        window = int.from_bytes(data[byte:byte + 3].ljust(3, b"\x00"), "big")
        shift = 24 - (bitpos & 7) - width
        code = (window >> shift) & ((1 << width) - 1)
        bitpos += width
        if code == 256:
            reset()
            width = 9
            prev = None
            continue
        if code == 257:
            break
        if prev is None:
            entry = table[code]
        elif code < len(table):
            entry = table[code]
            table.append(prev + entry[:1])
        else:
            entry = prev + prev[:1]
            table.append(entry)
        out += entry
        prev = entry
        if len(table) + 1 >= (1 << width) and width < 12:
            width += 1
    return bytes(out)


def reproject_basemap(rgb: np.ndarray, n: int, saturation: float = 1.35, contrast: float = 1.06) -> np.ndarray:
    """Equirretangular (lon -180..180, lat 90..-90) -> Mercator, bilinear, com cores realcadas."""
    h0, w0 = rgb.shape[:2]
    src = rgb.astype(np.float32)
    lon = mercator_longitudes(n)
    lat = mercator_latitudes(n)
    px = (lon + 180.0) / (360.0 / w0) - 0.5
    py = (90.0 - lat) / (180.0 / h0) - 0.5
    x0 = np.floor(px).astype(int)
    y0 = np.floor(py).astype(int)
    fx = (px - x0)[None, :, None]
    fy = (py - y0)[:, None, None]
    xa = x0 % w0
    xb = (x0 + 1) % w0
    ya = np.clip(y0, 0, h0 - 1)
    yb = np.clip(y0 + 1, 0, h0 - 1)
    top = src[ya][:, xa] * (1 - fx) + src[ya][:, xb] * fx
    bot = src[yb][:, xa] * (1 - fx) + src[yb][:, xb] * fx
    out = top * (1 - fy) + bot * fy
    luma = (out * np.array([0.299, 0.587, 0.114], dtype=np.float32)).sum(axis=2, keepdims=True)
    out = luma + (out - luma) * saturation
    out = (out - 128.0) * contrast + 128.0
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


def png_to_webp(png: bytes, quality: int = 80) -> tuple[bytes, str]:
    ff = shutil.which("ffmpeg")
    if not ff:
        raise OmzError("ffmpeg nao encontrado: necessario para gravar a base em WebP")
    p = subprocess.run(
        [ff, "-hide_banner", "-loglevel", "error", "-f", "png_pipe", "-i", "pipe:0",
         "-c:v", "libwebp", "-quality", str(quality), "-compression_level", "6",
         "-f", "webp", "pipe:1"],
        input=png, capture_output=True, check=False)
    if p.returncode != 0 or not p.stdout:
        raise OmzError("ffmpeg falhou ao converter a base para WebP")
    ver = subprocess.run([ff, "-version"], capture_output=True, text=True).stdout.splitlines()[0]
    return p.stdout, ver


# ---------------------------------------------------------------- principal


def build(out: Path, cache: Path, offline: bool = False) -> dict:
    woa = fetch_pinned(S.WOA_URL, cache / S.WOA_FILE_NAME, S.WOA_SHA256, offline)
    ne = fetch_pinned(S.NE_URL, cache / S.NE_FILE_NAME, S.NE_SHA256, offline)
    m, woa_meta = min_oxygen_0_1000(cache / S.WOA_FILE_NAME)
    classes = classify(m)
    overlay_idx = reproject_classes(classes, S.OVERLAY_SIZE)
    overlay = write_indexed_png(overlay_idx, S.CLASS_COLORS)

    with zipfile.ZipFile(io.BytesIO(ne)) as z:
        names = [n for n in z.namelist() if n.endswith(S.NE_TIF_NAME)]
        if len(names) != 1:
            raise OmzError("zip do Natural Earth sem o TIFF esperado")
        tif = z.read(names[0])
    base_rgb = reproject_basemap(read_tiff_rgb(tif), S.BASEMAP_SIZE)
    basemap, ffver = png_to_webp(write_rgb_png(base_rgb))

    counts = {str(k): int((classes == k).sum()) for k in range(4)}
    meta = {
        "schema": "sentinela.omz-map.v1",
        "title": "Zonas de minimo de oxigenio (OMZ) do oceano aberto",
        "definition": {
            "metric": "menor oxigenio dissolvido entre 0 e 1000 m de profundidade, por celula de 1 grau",
            "units": "umol/kg",
            "depth_window_m": [0, S.DEPTH_MAX_M],
            "classes": [
                {"code": 3, "label": "< 20 µmol/kg", "meaning": "OMZ intensa (subóxica)",
                 "rgba": list(S.CLASS_COLORS[3])},
                {"code": 2, "label": "20 a < 60 µmol/kg", "meaning": "hipóxica",
                 "rgba": list(S.CLASS_COLORS[2])},
                {"code": 1, "label": "≥ 60 µmol/kg em toda a faixa 0–1000 m", "meaning": "sem OMZ",
                 "rgba": list(S.CLASS_COLORS[1])},
                {"code": 0, "label": "terra / sem dado", "meaning": "transparente",
                 "rgba": list(S.CLASS_COLORS[0])},
            ],
        },
        "projection": {
            "name": "Web Mercator (EPSG:3857)",
            "bounds": [[-S.MERCATOR_MAX_LAT, -180.0], [S.MERCATOR_MAX_LAT, 180.0]],
            "note": "imagens quadradas; usar com L.imageOverlay(url, bounds) no Leaflet padrao",
        },
        "overlay": {
            "file": S.OVERLAY_NAME,
            "width": S.OVERLAY_SIZE,
            "height": S.OVERLAY_SIZE,
            "format": "PNG indexado com transparencia",
            "resampling": "vizinho mais proximo",
            "sha256": sha256_bytes(overlay),
            "bytes": len(overlay),
        },
        "basemap": {
            "file": S.BASEMAP_NAME,
            "width": S.BASEMAP_SIZE,
            "height": S.BASEMAP_SIZE,
            "format": "WebP",
            "resampling": "bilinear; saturacao x1.35, contraste x1.06",
            "sha256": sha256_bytes(basemap),
            "bytes": len(basemap),
            "encoder": ffver,
            "source": {
                "product": S.NE_PRODUCT,
                "url": S.NE_URL,
                "sha256_zip": sha256_bytes(ne),
                "license": S.NE_LICENSE,
                "license_url": S.NE_LICENSE_URL,
                "attribution": "Made with Natural Earth",
            },
        },
        "grid_cell_counts_1deg": counts,
        "source": {
            "product": S.WOA_PRODUCT,
            "file": S.WOA_FILE_NAME,
            "url": S.WOA_URL,
            "sha256": sha256_bytes(woa),
            "bytes": len(woa),
            "version": S.WOA_VERSION,
            "period": S.WOA_PERIOD,
            "variable": "o_an (media analisada objetivamente)",
            "netcdf_title": woa_meta["title"],
            "netcdf_date_modified": woa_meta["date_modified"],
            "citation": S.WOA_CITATION,
            "doi": S.WOA_DOI,
            "license": S.WOA_LICENSE,
            "license_url": S.WOA_LICENSE_URL,
        },
        "generator": "sentinela/climate_hypoxia/omz/generate.py (execucao manual)",
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / S.OVERLAY_NAME).write_bytes(overlay)
    (out / S.BASEMAP_NAME).write_bytes(basemap)
    (out / S.METADATA_NAME).write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return meta


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True, help="pasta de saida")
    ap.add_argument("--cache", type=Path, required=True, help="pasta para os downloads (reutilizada)")
    ap.add_argument("--offline", action="store_true", help="nao baixa; exige os arquivos no cache")
    a = ap.parse_args(argv)
    try:
        meta = build(a.out, a.cache, a.offline)
    except OmzError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({
        "overlay": meta["overlay"]["sha256"],
        "basemap": meta["basemap"]["sha256"],
        "counts": meta["grid_cell_counts_1deg"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
