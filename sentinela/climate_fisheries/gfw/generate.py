"""Gera os arquivos estaticos do mapa de atividade de pesca aparente (Global Fishing Watch) para o site.

Uso (manual), a partir da raiz do repositorio:

    python -m sentinela.climate_fisheries.gfw.generate --out /tmp/gfw --cache /tmp/gfw-cache

Passos:
1. Baixa do Zenodo (ou reutiliza do cache) os zips mensais de 0,1 grau de cada ano (2013-2024) e
   confere tamanho, md5 (publicado no Zenodo) e sha256 (fixado em sources.py).
2. Soma fishing_hours dos 12 meses, de todas as bandeiras e artes, em celulas de 0,5 grau.
3. Classifica cada celula em 6 classes logaritmicas fixas (iguais em todos os anos).
4. Reprojeta (vizinho mais proximo) para Web Mercator (EPSG:3857), imagem quadrada lon -180..180,
   lat +-85.0511, e grava um PNG indexado com transparencia por ano (gfw-AAAA.png).
5. Grava gfw-map.json: classes, projecao, totais por ano, participacao por grupo de arte, proveniencia.

Nao acessa o Supabase e nao usa nenhuma chave ou token. Nao versiona os zips (1,1 GB).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import shutil
import sys
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from sentinela.climate_hypoxia.omz.generate import (
    mercator_latitudes,
    mercator_longitudes,
    write_indexed_png,
)

from . import sources as S


class GfwError(RuntimeError):
    pass


def digests(path: Path) -> tuple[str, str, int]:
    md5, sha = hashlib.md5(), hashlib.sha256()
    n = 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            md5.update(chunk)
            sha.update(chunk)
            n += len(chunk)
    return md5.hexdigest(), sha.hexdigest(), n


def fetch_pinned(year: int, cache: Path, offline: bool = False, files: dict | None = None) -> Path:
    pins = (files or S.FILES)[year]
    dest = cache / S.file_name(year)
    if not dest.exists():
        if offline:
            raise GfwError(f"{dest.name} nao esta no cache e --offline foi pedido")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        req = urllib.request.Request(S.FILE_URL_TEMPLATE.format(name=dest.name),
                                     headers={"User-Agent": S.USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=600) as r, open(tmp, "wb") as f:
                shutil.copyfileobj(r, f)
        except Exception as exc:  # noqa: BLE001 - mensagem curta, sem detalhes de rede
            raise GfwError(f"falha ao baixar {dest.name}: {exc}") from exc
        tmp.replace(dest)
    md5, sha, n = digests(dest)
    if n != pins["bytes"]:
        raise GfwError(f"tamanho de {dest.name} diferente do publicado: {n} != {pins['bytes']}")
    if md5 != pins["md5"]:
        raise GfwError(f"md5 de {dest.name} diferente do publicado no Zenodo: {md5}")
    if sha != pins["sha256"]:
        raise GfwError(f"sha256 de {dest.name} diferente do fixado: {sha}")
    return dest


# ---------------------------------------------------------------- agregacao


@dataclass
class YearAgg:
    year: int
    grid: np.ndarray  # (360, 720) horas de pesca aparente, linha 0 = lat -90..-89.5
    rows: int = 0
    months: set[int] = field(default_factory=set)
    groups: dict[str, float] = field(default_factory=dict)

    @property
    def total(self) -> float:
        return float(self.grid.sum())


def grid_shape() -> tuple[int, int]:
    return int(round(180 / S.GRID_DEG)), int(round(360 / S.GRID_DEG))


def aggregate_zip(path: Path, year: int) -> YearAgg:
    """Soma fishing_hours do ano na grade de 0,5 grau, a partir dos CSVs mensais de 0,1 grau."""
    nlat, nlon = grid_shape()
    step = int(round(S.GRID_DEG * 10))  # celulas de 0,1 grau por celula da grade
    grid = np.zeros((nlat, nlon), dtype=np.float64)
    agg = YearAgg(year=year, grid=grid, groups={g: 0.0 for g in S.GROUP_ORDER})
    with zipfile.ZipFile(path) as z:
        names = sorted(n for n in z.namelist() if n.endswith(".csv"))
        if not names:
            raise GfwError(f"{path.name} sem CSV")
        for name in names:
            with z.open(name) as raw:
                reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
                header = tuple(next(reader))
                if header != S.EXPECTED_COLUMNS:
                    raise GfwError(f"colunas inesperadas em {name}: {header}")
                ri: list[int] = []
                ci: list[int] = []
                vals: list[float] = []
                for row in reader:
                    if int(row[1]) != year:
                        raise GfwError(f"{name}: linha de outro ano ({row[1]})")
                    agg.months.add(int(row[2]))
                    gear = row[6]
                    group = S.GEAR_GROUPS.get(gear)
                    if group is None:
                        raise GfwError(f"{name}: tipo de arte desconhecido {gear!r}")
                    fh = float(row[8])
                    if fh < 0:
                        raise GfwError(f"{name}: fishing_hours negativo")
                    # Canto inferior esquerdo em decimos de grau (inteiro exato, sem erro de ponto flutuante).
                    lat10 = round((float(row[3]) + 90.0) * 10)
                    lon10 = round((float(row[4]) + 180.0) * 10)
                    if not (0 <= lat10 < 1800 and 0 <= lon10 < 3600):
                        raise GfwError(f"{name}: coordenada fora da grade ({row[3]}, {row[4]})")
                    agg.rows += 1
                    if fh == 0:
                        continue
                    agg.groups[group] += fh
                    ri.append(lat10 // step)
                    ci.append(lon10 // step)
                    vals.append(fh)
                if vals:
                    np.add.at(grid, (np.asarray(ri), np.asarray(ci)), np.asarray(vals))
    return agg


def classify(grid: np.ndarray) -> np.ndarray:
    """0 = sem pesca aparente; 1..6 = classes logaritmicas de S.CLASS_LIMITS_H."""
    c = np.zeros(grid.shape, dtype=np.uint8)
    pos = grid > 0
    c[pos] = 1
    for k, lim in enumerate(S.CLASS_LIMITS_H):
        c[pos & (grid >= lim)] = k + 2
    return c


def reproject_classes(classes: np.ndarray, n: int) -> np.ndarray:
    """Vizinho mais proximo: grade regular (lat crescente) -> Mercator n x n (norte em cima)."""
    lat = mercator_latitudes(n, S.MERCATOR_MAX_LAT)
    lon = mercator_longitudes(n)
    nlat, nlon = classes.shape
    j = np.clip(np.floor((lat + 90.0) / (180.0 / nlat)).astype(int), 0, nlat - 1)
    i = np.clip(np.floor((lon + 180.0) / (360.0 / nlon)).astype(int), 0, nlon - 1)
    return classes[j[:, None], i[None, :]]


def concentration_cells(grid: np.ndarray, share: float) -> int:
    v = np.sort(grid.ravel())[::-1]
    tot = v.sum()
    if tot <= 0:
        return 0
    return int(np.searchsorted(np.cumsum(v) / tot, share) + 1)


# ---------------------------------------------------------------- principal


def build(out: Path, cache: Path, offline: bool = False, years: tuple[int, ...] | None = None,
          files: dict | None = None, size: int | None = None) -> dict:
    years = years or S.YEARS
    files = files or S.FILES
    size = size or S.OVERLAY_SIZE
    out.mkdir(parents=True, exist_ok=True)
    entries = []
    for y in years:
        path = fetch_pinned(y, cache, offline, files)
        agg = aggregate_zip(path, y)
        if agg.months != set(range(1, 13)):
            raise GfwError(f"{y}: meses incompletos {sorted(agg.months)}")
        total = agg.total
        gsum = sum(agg.groups.values())
        if total <= 0 or abs(gsum - total) > 1e-6 * total + 1e-6:
            raise GfwError(f"{y}: soma por arte ({gsum}) difere do total da grade ({total})")
        classes = classify(agg.grid)
        png = write_indexed_png(reproject_classes(classes, size), S.CLASS_COLORS)
        (out / S.overlay_name(y)).write_bytes(png)
        md5, sha, n = digests(path)
        entries.append({
            "year": y,
            "file": S.overlay_name(y),
            "sha256": hashlib.sha256(png).hexdigest(),
            "bytes": len(png),
            "provisional": y in S.PROVISIONAL_YEARS,
            "fishing_hours": round(total, 1),
            "cells_with_fishing": int((agg.grid > 0).sum()),
            "cells_for_50pct": concentration_cells(agg.grid, 0.5),
            "class_cell_counts": {str(k): int((classes == k).sum()) for k in range(1, 7)},
            "gear_share_pct": {g: round(agg.groups[g] / total * 100, 1) for g in S.GROUP_ORDER},
            "csv_rows": agg.rows,
            "source": {"file": path.name, "bytes": n, "md5": md5, "sha256": sha,
                       "url": S.FILE_URL_TEMPLATE.format(name=path.name)},
        })
    meta = {
        "schema": "sentinela.gfw-effort-map.v1",
        "title": "Horas de pesca aparente de barcos com AIS (Global Fishing Watch)",
        "definition": {
            "metric": "soma anual de fishing_hours (todas as bandeiras e artes) por celula de 0,5 grau",
            "units": "horas",
            "grid_deg": S.GRID_DEG,
            "class_limits_h": list(S.CLASS_LIMITS_H),
            "classes": [
                {"code": k, "label": S.CLASS_LABELS[k - 1], "rgba": list(S.CLASS_COLORS[k])}
                for k in range(1, 7)
            ],
            "no_data": "sem pesca aparente detectada: transparente",
            "gear_groups": {g: S.GROUP_LABELS[g] for g in S.GROUP_ORDER},
            "gear_mapping": S.GEAR_GROUPS,
        },
        "projection": {
            "name": "Web Mercator (EPSG:3857)",
            "bounds": [[-S.MERCATOR_MAX_LAT, -180.0], [S.MERCATOR_MAX_LAT, 180.0]],
            "size_px": size,
            "resampling": "vizinho mais proximo",
            "note": "imagens quadradas; usar com L.imageOverlay(url, bounds) no Leaflet padrao",
        },
        "years": entries,
        "source": {
            "title": S.DATASET_TITLE,
            "version": S.DATASET_VERSION,
            "record": S.ZENODO_RECORD_URL,
            "doi": S.DATASET_DOI,
            "citation": S.DATASET_CITATION,
            "paper_citation": S.PAPER_CITATION,
            "paper_doi": S.PAPER_DOI,
            "license": S.LICENSE,
            "license_url": S.LICENSE_URL,
            "attribution": S.ATTRIBUTION,
            "attribution_url": S.ATTRIBUTION_URL,
            "terms_url": S.TERMS_URL,
        },
        "generator": "sentinela/climate_fisheries/gfw/generate.py (execucao manual)",
    }
    (out / S.METADATA_NAME).write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")
    return meta


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True, help="pasta de saida")
    ap.add_argument("--cache", type=Path, required=True, help="pasta para os zips (reutilizada)")
    ap.add_argument("--offline", action="store_true", help="nao baixa; exige os zips no cache")
    a = ap.parse_args(argv)
    try:
        meta = build(a.out, a.cache, a.offline)
    except GfwError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({str(e["year"]): e["fishing_hours"] for e in meta["years"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
