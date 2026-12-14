"""Monta os registros (todas as tabelas da migration 053) a partir dos arquivos baixados; nunca altera dados."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import numpy as np

from . import mhw
from .fetch import Fetched
from .parse import BaaCounts, MapCell, ReefMask, VsFile, parse_vs
from .sources import (
    ALERT1,
    MHW_BASELINE,
    OISST_FIRST_YEAR,
    REEF_MASK_SHA256,
    STATIONS,
    oisst_url,
    vs_url,
)

BASELINE_LABEL = f"{MHW_BASELINE[0]}-{MHW_BASELINE[1]}"
VS_REVISION_DAYS = 14  # a NOAA pode revisar os dias mais recentes do arquivo da estacao
VS_STALE_DAYS = 5
TOL = 1e-3


@dataclass
class Built:
    stations: list[dict[str, Any]] = field(default_factory=list)
    daily: list[dict[str, Any]] = field(default_factory=list)
    annual: list[dict[str, Any]] = field(default_factory=list)
    info: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- estacoes virtuais


def vs_annual(station_key: str, vs: VsFile) -> list[dict[str, Any]]:
    by_year: dict[int, list] = {}
    for r in vs.rows:
        if r.dhw is not None and r.baa is not None:
            by_year.setdefault(r.day.year, []).append(r)
    out = []
    for year, rows in sorted(by_year.items()):
        top = max(rows, key=lambda r: (r.dhw, -r.day.toordinal()))
        out.append({
            "station_key": station_key, "year": year, "max_dhw": top.dhw, "max_dhw_date": top.day.isoformat(),
            "max_baa": max(r.baa for r in rows), "days_alert1_plus": sum(1 for r in rows if r.baa >= ALERT1),
            "days_with_data": len(rows),
        })
    return out


def build_vs(fetched: Fetched, station_key: str, last_db: date | None, today: date) -> tuple[Built, VsFile]:
    station = STATIONS[station_key]
    if fetched.url != vs_url(station):
        raise ValueError(f"URL inesperada para a estacao {station_key}")
    vs = parse_vs(fetched.ascii(), station)
    built = Built()
    built.stations.append({
        "station_key": station_key, "label": station.label, "header_name": vs.name,
        "center_lat": vs.center_lat, "center_lon": vs.center_lon,
        "lat_min": station.lat_min, "lat_max": station.lat_max, "lon_min": station.lon_min, "lon_max": station.lon_max,
        "mmm_c": vs.mmm, "monthly_clim_c": vs.monthly,
        "first_dhw_date": vs.first_dhw.isoformat(), "first_baa_date": vs.first_baa.isoformat(),
        "last_obs_date": vs.rows[-1].day.isoformat(), "source_url": fetched.url, "source_sha256": fetched.sha256,
        "source_last_modified": fetched.last_modified,
    })
    since = None if last_db is None else last_db - timedelta(days=VS_REVISION_DAYS)
    for r in vs.rows:
        if since is not None and r.day <= since:
            continue
        built.daily.append({
            "station_key": station_key, "obs_date": r.day.isoformat(), "sst_min_c": r.sst_min, "sst_max_c": r.sst_max,
            "sst_90hs_c": r.sst_90hs, "ssta_90hs_c": r.ssta_90hs, "hotspot_90_c": r.hs_90, "dhw": r.dhw,
            "baa_7d_max": r.baa, "source_sha256": fetched.sha256,
        })
    built.annual = vs_annual(station_key, vs)
    last = vs.rows[-1]
    age = (today - last.day).days
    if age > VS_STALE_DAYS:
        built.warnings.append(f"estacao {station_key}: ultimo dia {last.day} tem {age} dias")
    built.info.append(
        f"estacao {station_key} dias={len(vs.rows)} {vs.rows[0].day}->{last.day} lacunas={vs.missing_days} "
        f"gravar={len(built.daily)} "
        f"ultimo DHW={last.dhw} BAA={last.baa}"
    )
    return built, vs


# ---------------------------------------------------------------- ondas de calor (OISST)

Point = tuple[float, str, str]  # (sst, source_url, source_sha256)


def years_to_fetch(existing: dict[str, dict[date, dict[str, Any]]], today: date) -> list[int]:
    """Todos os anos se o banco nao tiver a serie continua desde 1982; senao so o ano do ultimo dia gravado e o atual."""
    lasts = []
    for rows in existing.values():
        if not rows:
            return list(range(OISST_FIRST_YEAR, today.year + 1))
        first, last = min(rows), max(rows)
        if first != date(OISST_FIRST_YEAR, 1, 1) or len(rows) != (last - first).days + 1:
            return list(range(OISST_FIRST_YEAR, today.year + 1))
        lasts.append(last)
    start = min(lasts).year if lasts else OISST_FIRST_YEAR
    return list(range(start, today.year + 1))


@dataclass
class MhwBuilt:
    daily: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    stale_events: dict[str, list[str]] = field(default_factory=dict)
    info: list[str] = field(default_factory=list)


def _same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    for k in ("sst_c", "clim_c", "p90_c"):
        if abs(float(a[k]) - float(b[k])) > TOL:
            return False
    return bool(a["in_event"]) == bool(b["in_event"]) and int(a["category"]) == int(b["category"]) \
        and a.get("source_sha256") == b.get("source_sha256")


def build_mhw(
    series: dict[str, dict[date, Point]],
    existing: dict[str, dict[date, dict[str, Any]]],
    existing_events: dict[str, set[str]],
) -> MhwBuilt:
    out = MhwBuilt()
    for box, points in series.items():
        days = sorted(points)
        if not days or days[0] != date(OISST_FIRST_YEAR, 1, 1) or len(days) != (days[-1] - days[0]).days + 1:
            raise ValueError(f"serie OISST da caixa {box} incompleta ou com lacunas")
        sst = np.array([points[d][0] for d in days])
        clim, p90 = mhw.climatology(days, sst, MHW_BASELINE)
        rows, events = mhw.detect(days, sst, clim, p90)
        old = existing.get(box, {})
        changed = 0
        for r in rows:
            rec = {
                "box_key": box, "obs_date": r.day.isoformat(), "sst_c": r.sst, "clim_c": r.clim, "p90_c": r.p90,
                "in_event": r.in_event, "category": r.category, "baseline": BASELINE_LABEL,
                "source_url": points[r.day][1], "source_sha256": points[r.day][2],
            }
            if r.day in old and _same(rec, old[r.day]):
                continue
            changed += 1
            out.daily.append(rec)
        keys = set()
        for e in events:
            keys.add(e.start.isoformat())
            out.events.append({
                "box_key": box, "start_date": e.start.isoformat(), "end_date": e.end.isoformat(),
                "duration_days": e.duration, "peak_date": e.peak.isoformat(), "intensity_max_c": e.intensity_max,
                "intensity_mean_c": e.intensity_mean, "intensity_cum_c": e.intensity_cumulative,
                "category": e.category, "ongoing": e.ongoing, "baseline": BASELINE_LABEL,
            })
        stale = sorted(existing_events.get(box, set()) - keys)
        if stale:
            out.stale_events[box] = stale
        last = rows[-1]
        current = next((e for e in reversed(events) if e.ongoing), None)
        year_days = sum(1 for r in rows if r.in_event and r.day.year == last.day.year)
        out.info.append(
            f"mhw {box} dias={len(rows)} {days[0]}->{last.day} eventos={len(events)} gravar_dias={changed} "
            f"dias_em_onda_{last.day.year}={year_days} ultimo SST={last.sst:.2f} clim={last.clim:.2f} p90={last.p90:.2f}"
            + (f" evento_em_curso desde {current.start} cat={current.category}" if current else "")
        )
    return out


def merge_series(
    existing: dict[str, dict[date, dict[str, Any]]],
    fetched: dict[int, tuple[Fetched, dict[str, list[tuple[date, float]]]]],
) -> dict[str, dict[date, Point]]:
    series: dict[str, dict[date, Point]] = {}
    for box, rows in existing.items():
        series[box] = {
            d: (float(r["sst_c"]), str(r["source_url"]), str(r["source_sha256"])) for d, r in rows.items()
        }
    for year, (f, means) in sorted(fetched.items()):
        if f.url != oisst_url(year):
            raise ValueError(f"URL OISST inesperada para {year}")
        for box, values in means.items():
            target = series.setdefault(box, {})
            for d, v in values:
                target[d] = (round(v, 4), f.url, f.sha256)
    return series


# ---------------------------------------------------------------- estatistica global (BAA 8 categorias)


def global_row(counts: BaaCounts, f: Fetched) -> dict[str, Any]:
    row: dict[str, Any] = {"obs_date": counts.day.isoformat(), "n_reef": counts.n_reef, "n_valid": counts.n_valid}
    for level, n in enumerate(counts.counts):
        row[f"n_level{level}"] = n
    row |= {"source_url": f.url, "source_sha256": f.sha256, "mask_sha256": REEF_MASK_SHA256}
    return row


def pct_alert(row: dict[str, Any]) -> float:
    return 100.0 * sum(int(row[f"n_level{k}"]) for k in range(ALERT1, 8)) / int(row["n_valid"])


def pct_warning_plus(row: dict[str, Any]) -> float:
    return 100.0 * sum(int(row[f"n_level{k}"]) for k in range(2, 8)) / int(row["n_valid"])


def global_annual(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_year: dict[int, dict[str, dict[str, Any]]] = {}
    for r in rows:
        day = str(r["obs_date"])[:10]
        by_year.setdefault(int(day[:4]), {})[day] = r
    out = []
    for year, days in sorted(by_year.items()):
        ordered = [days[d] for d in sorted(days)]
        alert = [pct_alert(r) for r in ordered]
        k = int(np.argmax(alert))
        out.append({
            "year": year, "n_days": len(ordered), "max_pct_alert": round(alert[k], 4),
            "max_pct_alert_date": str(ordered[k]["obs_date"])[:10], "mean_pct_alert": round(float(np.mean(alert)), 4),
            "max_pct_warning_plus": round(max(max(pct_warning_plus(r) for r in ordered), alert[k]), 4),
        })
    return out


def check_mask(f: Fetched, mask: ReefMask) -> None:
    if f.sha256 != REEF_MASK_SHA256:
        raise ValueError("mascara de recifes do CRW mudou (sha256 diferente do conferido); revisar antes de usar")
    if mask.n_reef <= 0:
        raise ValueError("mascara de recifes vazia")


# ---------------------------------------------------------------- mapa regional


def map_rows(cells: list[MapCell], day: date, f: Fetched) -> list[dict[str, Any]]:
    return [
        {"cell_lat": c.lat, "cell_lon": c.lon, "map_date": day.isoformat(), "dhw_mean": c.dhw_mean,
         "dhw_max": c.dhw_max, "n_px": c.n_px, "source_url": f.url, "source_sha256": f.sha256}
        for c in cells
    ]
