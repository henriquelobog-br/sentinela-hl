"""Utilitarios de teste: fixtures reais baixadas em 14/12/2026 e arquivos sinteticos montados em memoria.

- vs_abrolhos_reefs.txt.gz: arquivo completo da estacao (1985-01-01 a 2026-12-12). As outras 6 estacoes ficam com o
  cabecalho, os 3 primeiros dias e os 120 ultimos (a lacuna e aceita e contada, como na NOAA).
- oisst_2024.nc.gz: recorte NCSS real de 2024; oisst_box_means.csv.gz: medias diarias das 2 caixas, 1982-2026.
- ct5km_baa5_v3.1_20240415.nc.gz: BAA de 8 categorias real de 15/04/2024.
- reef_mask_idx.npy.gz: posicoes (linha, coluna da grade global) dos 57.504 pixels da reef_mask oficial; o teste
  remonta um netCDF no formato do Thermal History v3.5 (o arquivo original tem 140 MB).
"""

from __future__ import annotations

import csv
import gzip
import hashlib
from datetime import date
from pathlib import Path

import netCDF4
import numpy as np

from sentinela.climate_marine_heat.fetch import Fetched, NotPublished
from sentinela.climate_marine_heat.sources import BOXES, STATIONS, oisst_url, vs_url

FIX = Path(__file__).parent / "fixtures"
LAST_MODIFIED = "Sun, 13 Dec 2026 20:57:50 GMT"


def gz(name: str) -> bytes:
    return gzip.decompress((FIX / name).read_bytes())


def fetched(url: str, body: bytes) -> Fetched:
    return Fetched(url, body, hashlib.sha256(body).hexdigest(), LAST_MODIFIED)


def vs_text(key: str) -> str:
    return gz(f"vs_{STATIONS[key].slug}.txt.gz").decode("ascii")


def box_means() -> dict[str, dict[date, float]]:
    out: dict[str, dict[date, float]] = {b: {} for b in BOXES}
    with gzip.open(FIX / "oisst_box_means.csv.gz", "rt") as fh:
        for row in csv.DictReader(fh):
            d = date.fromisoformat(row["date"])
            for b in BOXES:
                out[b][d] = float(row[b])
    return out


def _write_nc(build) -> bytes:
    ds = netCDF4.Dataset("mem.nc", mode="w", memory=1024, format="NETCDF4")
    build(ds)
    return bytes(ds.close())


def reef_mask_nc(drop: int = 0) -> bytes:
    with gzip.open(FIX / "reef_mask_idx.npy.gz") as fh:
        idx = np.load(fh)
    lat = np.round(-35.275 + 0.05 * np.arange(1390), 3)
    lon = np.round(-179.975 + 0.05 * np.arange(7200), 3)
    mask = np.zeros((1390, 7200), dtype="i1")
    rows = np.rint(((89.975 - 0.05 * idx[:, 0]) - lat[0]) / 0.05).astype(int)
    mask[rows, idx[:, 1]] = 1
    if drop:
        r, c = np.nonzero(mask)
        mask[r[:drop], c[:drop]] = 0

    def build(ds):
        ds.createDimension("lat", 1390)
        ds.createDimension("lon", 7200)
        ds.createVariable("lat", "f8", ("lat",))[:] = lat
        ds.createVariable("lon", "f8", ("lon",))[:] = lon
        v = ds.createVariable("reef_mask", "i1", ("lat", "lon"), zlib=True)
        v.flag_meanings = "non-reef reef"
        v[:] = mask

    return _write_nc(build)


def crw_grid_nc(day: date, var: str, fill_window: float | None = None, valid_max: int = 7) -> bytes:
    """Arquivo diario sintetico no formato do CRW 5 km (so a janela do mapa com dado, se pedido)."""
    lat = np.round(89.975 - 0.05 * np.arange(3600), 3).astype("f4")
    lon = np.round(-179.975 + 0.05 * np.arange(7200), 3).astype("f4")
    seconds = int((date(day.year, day.month, day.day) - date(1981, 1, 1)).days * 86400 + 43200)

    def build(ds):
        ds.createDimension("time", 1)
        ds.createDimension("lat", 3600)
        ds.createDimension("lon", 7200)
        t = ds.createVariable("time", "i4", ("time",))
        t.units = "seconds since 1981-01-01 00:00:00"
        t[:] = [seconds]
        ds.createVariable("lat", "f4", ("lat",))[:] = lat
        ds.createVariable("lon", "f4", ("lon",))[:] = lon
        if var == "degree_heating_week":
            v = ds.createVariable(var, "i2", ("time", "lat", "lon"), zlib=True, fill_value=-32768)
            v.scale_factor = 0.01
            data = np.full((1, 3600, 7200), -32768, dtype="i2")
            if fill_window is not None:
                data[0, 1800:2320, 2600:3040] = round(fill_window * 100)
            v.set_auto_maskandscale(False)
            v[:] = data
            v.set_auto_maskandscale(True)
        else:
            v = ds.createVariable(var, "u1", ("time", "lat", "lon"), zlib=True, fill_value=251)
            v.valid_max = valid_max
            v[:] = np.zeros((1, 3600, 7200), dtype="u1")

    return _write_nc(build)


class FixtureFetcher:
    """Responde URLs conhecidas com bytes; o resto vira NotPublished (404) e fica registrado."""

    def __init__(self, table: dict[str, bytes] | None = None, failing: set[str] | None = None) -> None:
        self.table = dict(table or {})
        self.failing = failing or set()
        self.calls: list[str] = []

    def fetch(self, url: str) -> Fetched:
        self.calls.append(url)
        if url in self.failing:
            from sentinela.climate_marine_heat.fetch import MarineHeatFetchError

            raise MarineHeatFetchError(f"{url}: HTTP 503")
        if url not in self.table:
            raise NotPublished(f"{url}: HTTP 404")
        return fetched(url, self.table[url])


def vs_table() -> dict[str, bytes]:
    return {vs_url(s): vs_text(k).encode("ascii") for k, s in STATIONS.items()}


def oisst_table(year: int = 2024) -> dict[str, bytes]:
    return {oisst_url(year): gz("oisst_2024.nc.gz")}


class FakeStore:
    def __init__(self, *, mhw=None, events=None, vs_last=None, global_rows=None, fail_on: str | None = None):
        self.mhw = mhw or {}
        self.events = events or {}
        self.vs_last = vs_last or {}
        self.globals = global_rows or []
        self.fail_on = fail_on
        self.upserts: list[tuple[str, int]] = []
        self.rows: dict[str, list[dict]] = {}
        self.deleted: list[tuple[str, list[str]]] = []

    def upsert(self, table, records):
        from sentinela.climate_marine_heat.store import MarineHeatStoreError

        if table == self.fail_on:
            raise MarineHeatStoreError(f"upsert {table}: HTTP 500 erro")
        self.upserts.append((table, len(records)))
        self.rows.setdefault(table, []).extend(records)
        return len(records)

    def delete_events(self, box, starts):
        self.deleted.append((box, starts))
        return len(starts)

    def vs_last_date(self, key):
        return self.vs_last.get(key)

    def mhw_existing(self, box):
        return self.mhw.get(box, {})

    def mhw_event_starts(self, box):
        return self.events.get(box, set())

    def global_rows(self, start, end):
        return [r for r in self.globals if start.isoformat() <= str(r["obs_date"])[:10] <= end.isoformat()]

    def global_last_date(self):
        return max((date.fromisoformat(str(r["obs_date"])[:10]) for r in self.globals), default=None)
