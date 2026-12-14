"""Monta os registros do nivel do mar, aplica as travas contra o banco e produz avisos/infos (nunca altera dados).

Decisoes do Henrique (14/12/2026) refletidas aqui:
- D3: todos os dados dos maregrafos sao gravados iguais (sem marca de provisorio/suspeito). O detector de degraus
  so escreve no log.
- D4: a correcao do terreno (GNSS) so vale onde uma estacao proxima passa no controle de qualidade; o pipeline
  grava o resultado do controle de cada estacao avaliada e qual estacao e aplicada a cada maregrafo.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from email.utils import parsedate_to_datetime
from typing import Any, Optional

import numpy as np

from .fetch import Fetched
from .parse import (
    CuMap,
    CuPoint,
    MidasRow,
    MonthValue,
    SeaLevelContractError,
    monthly_means,
    parse_cu_series,
    parse_psmsl,
    parse_tenv3,
    parse_uhslc_daily,
    psmsl_files_from_zip,
)
from .regional import STATIC_ROWS, cu_global_mean_cm, cu_map_rows
from .sources import (
    CU_KEY,
    CU_SEGMENT,
    GAUGES,
    GLOBAL_STATION,
    GNSS_CANDIDATES,
    NGL_MIDAS_URL,
    NGL_SOLUTION,
    PSMSL_KEY,
    UHSLC_KEY,
    psmsl_member,
    psmsl_segment,
    tenv3_url,
    uhslc_segment,
)

CU_STEP_BLOCK_MM = 15.0  # passo maximo observado entre amostras: 8,1 mm (desvio 2,2)
CU_STEP_WARN_MM = 10.0
REBASE_TOLERANCE_MM = 5.0
REBASE_AGE_MONTHS = 24
FRESHNESS_DAYS = 200
MAP_CROSSCHECK_MM = 2.0  # mapa (media global) x serie (tendencia x duracao); observado 0,2 mm

# Detector de degraus (so log; D3).
STEP_GAP_DAYS = 5
STEP_WINDOW_DAYS = 20
STEP_DAILY_MM = 100.0
STEP_ANNUAL_MM = 90.0
STEP_MIN_MONTHS_PER_YEAR = 10

# Controle de qualidade do GNSS (mesmos criterios que reprovaram a BATF no plano).
GNSS_MIN_YEARS = 8.0
GNSS_MIN_EPOCHS = 2000
GNSS_MAX_SIGMA_MM_YR = 1.0
GNSS_MAX_RESID_SD_MM = 10.0
GNSS_MAX_SUBRANGE_MM_YR = 4.0
GNSS_MIN_POINTS_PER_THIRD = 300
GNSS_MAX_DISTANCE_KM = 10.0

SeriesKey = tuple[str, str, str, str]  # source_key, station_key, segment, period_type
Key = tuple[str, str, str, str, str]


@dataclass
class Built:
    records: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    info: list[str] = field(default_factory=list)


@dataclass
class GuardReport:
    errors: list[str] = field(default_factory=list)
    new_rows: int = 0
    revised_recent: int = 0


def iso_last_modified(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    try:
        return parsedate_to_datetime(raw).isoformat()
    except (TypeError, ValueError):
        return None


# ---------- estatistica (MQO + AR(1), mesmo metodo do plano) ----------

def ols_ar1(t: np.ndarray, v: np.ndarray) -> tuple[float, float]:
    """(tendencia por unidade de t, meia-largura do IC 95 % com correcao AR(1) dos residuos)."""
    x = t - t.mean()
    X = np.column_stack([np.ones_like(x), x])
    b = np.linalg.lstsq(X, v, rcond=None)[0]
    r = v - X @ b
    r1 = float(np.corrcoef(r[:-1], r[1:])[0, 1])
    r1 = max(min(r1, 0.99), -0.99)
    se = math.sqrt(float(r.var(ddof=2)) * float(np.linalg.inv(X.T @ X)[1, 1])) * math.sqrt((1 + r1) / (1 - r1))
    return float(b[1]), 1.96 * se


def deseasonalize(months: list[MonthValue]) -> tuple[np.ndarray, np.ndarray]:
    t = np.array([m.year + (m.month - 0.5) / 12 for m in months])
    v = np.array([m.value_mm for m in months])
    mm = np.array([m.month for m in months])
    clim = {k: v[mm == k].mean() for k in set(mm.tolist())}
    return t, v - np.array([clim[k] for k in mm])


# ---------- CU ----------

def build_cu(fetched: Fetched, release: str) -> Built:
    out = Built()
    points = parse_cu_series(fetched.ascii(), release=release)
    for a, b in zip(points, points[1:], strict=False):
        step = abs(b.value - a.value)
        if step > CU_STEP_BLOCK_MM:
            raise SeaLevelContractError(f"CU: salto de {step:.1f} mm em {b.t:.3f} (> {CU_STEP_BLOCK_MM})")
        if step > CU_STEP_WARN_MM:
            out.warnings.append(f"CU: salto de {step:.1f} mm em {b.t:.3f}")
    lm = iso_last_modified(fetched.last_modified)
    for p in points:
        out.records.append({
            "source_key": CU_KEY,
            "station_key": GLOBAL_STATION,
            "segment": CU_SEGMENT,
            "period_type": "tenday",
            "period_start": p.day.isoformat(),
            "period_center": round(p.t, 4),
            "value_mm": p.value,
            "n_obs": None,
            "seasonal": "removed",
            "gia_applied": True,
            "release_label": release,
            "source_url": fetched.url,
            "source_sha256": fetched.sha256,
            "source_last_modified": lm,
        })
    t = np.array([p.t for p in points])
    v = np.array([p.value for p in points])
    s, ci = ols_ar1(t, v)
    X = np.vander(t - 2010, 3, increasing=True)
    b = np.linalg.lstsq(X, v, rcond=None)[0]
    out.info.append(
        f"CU {release}: n={len(points)} {points[0].t:.3f}->{points[-1].t:.3f} ultimo={points[-1].value:.3f} mm; "
        f"tendencia {s:.2f} +/- {ci:.2f} mm/ano (IC95 AR1); aceleracao {2 * b[2]:.3f} mm/ano2"
    )
    return out


def cu_points(records: list[dict[str, Any]]) -> list[CuPoint]:
    return [
        CuPoint(r["period_center"], r["value_mm"], date.fromisoformat(r["period_start"]))
        for r in records
        if r["source_key"] == CU_KEY
    ]


# ---------- maregrafos ----------

def _month_record(source_key: str, station: str, segment: str, m: MonthValue, f: Fetched) -> dict[str, Any]:
    return {
        "source_key": source_key,
        "station_key": station,
        "segment": segment,
        "period_type": "month",
        "period_start": f"{m.year:04d}-{m.month:02d}-01",
        "period_center": round(m.year + (m.month - 0.5) / 12, 4),
        "value_mm": m.value_mm,
        "n_obs": m.n_obs,
        "seasonal": "retained",
        "gia_applied": False,
        "release_label": None,
        "source_url": f.url,
        "source_sha256": f.sha256,
        "source_last_modified": iso_last_modified(f.last_modified),
    }


def build_psmsl(fetched: Fetched) -> Built:
    out = Built()
    members = {g.key: psmsl_member(g.psmsl_id) for g in GAUGES.values()}
    files = psmsl_files_from_zip(fetched.body, list(members.values()))
    for key, g in GAUGES.items():
        months, flagged = parse_psmsl(files[members[key]], label=f"{g.psmsl_id}")
        if flagged:
            out.warnings.append(f"PSMSL {g.psmsl_id} {g.name}: {flagged} meses com flag de atencao descartados")
        seg = psmsl_segment(g.psmsl_id)
        out.records.extend(_month_record(PSMSL_KEY, key, seg, m, fetched) for m in months)
        out.info.append(_gauge_info(f"PSMSL {g.psmsl_id} {g.name}", months))
        out.warnings.extend(annual_steps(months, label=f"PSMSL {g.psmsl_id} {g.name}"))
    return out


def build_uhslc(fetched: Fetched, station: str) -> Built:
    out = Built()
    g = GAUGES[station]
    assert g.uhslc_fd_id is not None
    days = parse_uhslc_daily(fetched.ascii(), label=f"d{g.uhslc_fd_id}")
    months, dropped = monthly_means(days)
    seg = uhslc_segment(g.uhslc_fd_id)
    out.records.extend(_month_record(UHSLC_KEY, station, seg, m, fetched) for m in months)
    out.info.append(_gauge_info(f"UHSLC FD d{g.uhslc_fd_id} {g.name}", months) + f"; meses < 20 dias descartados={dropped}")
    out.warnings.extend(daily_steps(days, label=f"UHSLC FD d{g.uhslc_fd_id} {g.name}"))
    out.warnings.extend(annual_steps(months, label=f"UHSLC FD d{g.uhslc_fd_id} {g.name}"))
    return out


def _gauge_info(label: str, months: list[MonthValue]) -> str:
    t, a = deseasonalize(months)
    s, ci = ols_ar1(t, a)
    return (
        f"{label}: n={len(months)} {months[0].year}-{months[0].month:02d}->{months[-1].year}-{months[-1].month:02d}; "
        f"tendencia relativa {s:+.2f} +/- {ci:.2f} mm/ano (sazonal removida, IC95 AR1)"
    )


def daily_steps(days: list[tuple[date, float]], *, label: str) -> list[str]:
    """Degraus atravessando lacunas >= 5 dias (media de 20 dias antes x depois > 100 mm). So log."""
    out = []
    for i in range(1, len(days)):
        gap = (days[i][0] - days[i - 1][0]).days
        if gap < STEP_GAP_DAYS or i < STEP_WINDOW_DAYS or i + STEP_WINDOW_DAYS > len(days):
            continue
        before = sum(v for _, v in days[i - STEP_WINDOW_DAYS : i]) / STEP_WINDOW_DAYS
        after = sum(v for _, v in days[i : i + STEP_WINDOW_DAYS]) / STEP_WINDOW_DAYS
        if abs(after - before) > STEP_DAILY_MM:
            out.append(
                f"degrau {label}: {after - before:+.0f} mm entre {days[i - 1][0].isoformat()} e {days[i][0].isoformat()} "
                f"(lacuna de {gap - 1} dias; medias de {STEP_WINDOW_DAYS} dias); dado mantido sem alteracao"
            )
    return out


def annual_steps(months: list[MonthValue], *, label: str) -> list[str]:
    """Saltos entre medias anuais consecutivas (anos com >= 10 meses) > 90 mm. So log."""
    years: dict[int, list[float]] = {}
    for m in months:
        years.setdefault(m.year, []).append(m.value_mm)
    means = {y: sum(v) / len(v) for y, v in years.items() if len(v) >= STEP_MIN_MONTHS_PER_YEAR}
    out = []
    for y in sorted(means):
        if y - 1 in means and abs(means[y] - means[y - 1]) > STEP_ANNUAL_MM:
            out.append(
                f"degrau {label}: media anual {y - 1}->{y} {means[y] - means[y - 1]:+.0f} mm; dado mantido sem alteracao"
            )
    return out


# ---------- GNSS ----------

def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p = math.radians
    a = math.sin(p(lat2 - lat1) / 2) ** 2 + math.cos(p(lat1)) * math.cos(p(lat2)) * math.sin(p(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(a))


def _harmonic_fit(t: np.ndarray, u: np.ndarray) -> tuple[float, float]:
    X = np.column_stack([
        np.ones_like(t), t - t.mean(),
        np.sin(2 * np.pi * t), np.cos(2 * np.pi * t), np.sin(4 * np.pi * t), np.cos(4 * np.pi * t),
    ])
    c = np.linalg.lstsq(X, u, rcond=None)[0]
    return float(c[1]), float((u - X @ c).std())


def gnss_qc(m: MidasRow, t: np.ndarray, u: np.ndarray) -> dict[str, Any]:
    ols, resid = _harmonic_fit(t, u)
    edges = np.linspace(t[0], t[-1], 4)
    subs: list[float] = []
    for a, b in zip(edges[:-1], edges[1:], strict=True):
        sel = (t >= a) & (t <= b)
        subs.append(_harmonic_fit(t[sel], u[sel])[0] if sel.sum() >= GNSS_MIN_POINTS_PER_THIRD else float("nan"))
    sub_range = max(subs) - min(subs) if all(math.isfinite(s) for s in subs) else float("nan")
    reasons = []
    if m.years < GNSS_MIN_YEARS:
        reasons.append(f"serie de {m.years:.1f} anos (< {GNSS_MIN_YEARS:.0f})")
    if m.n_epochs < GNSS_MIN_EPOCHS:
        reasons.append(f"{m.n_epochs} epocas (< {GNSS_MIN_EPOCHS})")
    if m.up_sigma_mm_yr > GNSS_MAX_SIGMA_MM_YR:
        reasons.append(f"incerteza MIDAS {m.up_sigma_mm_yr:.2f} mm/ano (> {GNSS_MAX_SIGMA_MM_YR})")
    if resid > GNSS_MAX_RESID_SD_MM:
        reasons.append(f"residuo {resid:.1f} mm (> {GNSS_MAX_RESID_SD_MM:.0f})")
    if not math.isfinite(sub_range):
        reasons.append("subjanelas sem dados suficientes")
    elif sub_range > GNSS_MAX_SUBRANGE_MM_YR:
        reasons.append(f"tendencia varia {sub_range:.1f} mm/ano entre tercos (> {GNSS_MAX_SUBRANGE_MM_YR:.0f})")
    return {
        "ols_mm_yr": round(ols, 2),
        "resid_sd_mm": round(resid, 1),
        "sub1_mm_yr": round(subs[0], 2) if math.isfinite(subs[0]) else None,
        "sub2_mm_yr": round(subs[1], 2) if math.isfinite(subs[1]) else None,
        "sub3_mm_yr": round(subs[2], 2) if math.isfinite(subs[2]) else None,
        "sub_range_mm_yr": round(sub_range, 2) if math.isfinite(sub_range) else None,
        "usable": not reasons,
        "reason": "; ".join(reasons) if reasons else "aprovada",
    }


def build_gnss(midas: Fetched, midas_rows: dict[str, MidasRow], tenv3: dict[str, Fetched]) -> Built:
    """Uma linha por estacao avaliada; 'applied' = estacao aprovada mais proxima (<= 10 km) do maregrafo."""
    out = Built()
    rows: list[dict[str, Any]] = []
    for site, gauge_key in GNSS_CANDIDATES.items():
        if site not in tenv3:
            continue
        m = midas_rows.get(site)
        if m is None:
            raise SeaLevelContractError(f"MIDAS: estacao {site} ausente")
        f = tenv3[site]
        t, u = parse_tenv3(f.ascii(), site=site)
        qc = gnss_qc(m, t, u)
        dist = None
        if gauge_key is not None:
            g = GAUGES[gauge_key]
            dist = round(haversine_km(g.lat, g.lon, m.lat, m.lon), 2)
            if dist > GNSS_MAX_DISTANCE_KM:
                far = f"a {dist:.1f} km do maregrafo (> {GNSS_MAX_DISTANCE_KM:.0f} km), nao aplicada"
                qc["reason"] = f"{qc['reason']}; {far}" if not qc["usable"] else f"aprovada no controle de qualidade, mas {far}"
        rows.append({
            "gnss_site": site,
            "solution": NGL_SOLUTION,
            "gauge_station_key": gauge_key,
            "distance_km": dist,
            "lat": round(m.lat, 5),
            "lon": round(m.lon, 5),
            "t_start": round(m.t0, 4),
            "t_end": round(m.t1, 4),
            "years": round(m.years, 2),
            "n_epochs": m.n_epochs,
            "n_steps": m.n_steps,
            "up_mm_yr": round(m.up_mm_yr, 2),
            "up_sigma_mm_yr": round(m.up_sigma_mm_yr, 2),
            **qc,
            "applied": False,
            "midas_url": midas.url,
            "midas_sha256": midas.sha256,
            "tenv3_url": f.url,
            "tenv3_sha256": f.sha256,
            "source_last_modified": iso_last_modified(midas.last_modified),
        })
    for gauge_key in GAUGES:
        ok = [r for r in rows if r["gauge_station_key"] == gauge_key and r["usable"]
              and r["distance_km"] is not None and r["distance_km"] <= GNSS_MAX_DISTANCE_KM]
        if ok:
            best = min(ok, key=lambda r: r["distance_km"])
            best["applied"] = True
            out.info.append(
                f"GNSS {GAUGES[gauge_key].name}: correcao do terreno com {best['gnss_site']} "
                f"({best['distance_km']:.1f} km) vertical {best['up_mm_yr']:+.2f} +/- {best['up_sigma_mm_yr']:.2f} mm/ano (1 sigma MIDAS)"
            )
        else:
            out.info.append(f"GNSS {GAUGES[gauge_key].name}: sem correcao do terreno (nenhuma estacao aprovada a <= 10 km)")
    for r in rows:
        out.info.append(
            f"GNSS {r['gnss_site']} ({r['gauge_station_key'] or 'sem maregrafo'}; {r['distance_km'] if r['distance_km'] is not None else '-'} km): "
            f"MIDAS {r['up_mm_yr']:+.2f} +/- {r['up_sigma_mm_yr']:.2f}; {r['years']:.1f} anos; {r['n_epochs']} epocas; "
            f"residuo {r['resid_sd_mm']:.1f} mm; tercos {r['sub1_mm_yr']}/{r['sub2_mm_yr']}/{r['sub3_mm_yr']}; "
            f"{'APROVADA' if r['usable'] else 'REPROVADA'} ({r['reason']})"
        )
    out.records = rows
    return out


# ---------- regional ----------

def build_regional(cmap: Optional[CuMap], map_fetched: Optional[Fetched], cu_records: list[dict[str, Any]]) -> Built:
    out = Built()
    rows: list[dict[str, Any]] = [dict(r, is_static=True) for r in STATIC_ROWS]
    if cmap is not None and map_fetched is not None:
        cu_rows = cu_map_rows(cmap, url=map_fetched.url, sha256=map_fetched.sha256,
                              last_modified=iso_last_modified(map_fetched.last_modified))
        rows = [dict(r, is_static=False) for r in cu_rows] + rows
        pts = cu_points(cu_records)
        if pts:
            t = np.array([p.t for p in pts])
            v = np.array([p.value for p in pts])
            s, _ = ols_ar1(t, v)
            series_mm = s * (cmap.t1 - cmap.t0)
            map_mm = cu_global_mean_cm(cmap) * 10.0
            out.info.append(f"crosscheck mapa CU x serie: media global do mapa {map_mm:.1f} mm x tendencia*duracao {series_mm:.1f} mm")
            if abs(map_mm - series_mm) > MAP_CROSSCHECK_MM:
                out.warnings.append(f"crosscheck mapa CU x serie: diferenca {abs(map_mm - series_mm):.1f} mm (> {MAP_CROSSCHECK_MM})")
    out.records = rows
    return out


# ---------- travas ----------

def series_key(rec: dict[str, Any]) -> SeriesKey:
    return (rec["source_key"], rec["station_key"], rec["segment"], rec["period_type"])


def key_of(rec: dict[str, Any]) -> Key:
    return (*series_key(rec), rec["period_start"])


def _months_between(a: str, b: str) -> int:
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def guard(records: list[dict[str, Any]], existing: dict[Key, float], *, accept_rebase: bool) -> dict[SeriesKey, GuardReport]:
    """Trava fail-closed por serie: nao pode retroceder; historico antigo nao muda sem accept_rebase."""
    new_by: dict[SeriesKey, dict[str, float]] = {}
    for rec in records:
        new_by.setdefault(series_key(rec), {})[rec["period_start"]] = rec["value_mm"]
    old_by: dict[SeriesKey, dict[str, float]] = {}
    for k, v in existing.items():
        old_by.setdefault(k[:4], {})[k[4]] = v
    reports: dict[SeriesKey, GuardReport] = {}
    for series, new in new_by.items():
        rep = GuardReport()
        name = "/".join(series)
        old = old_by.get(series, {})
        latest_new = max(new)
        if old:
            if latest_new < max(old):
                rep.errors.append(f"{name}: fonte retrocedeu ({latest_new} < gravado {max(old)})")
            missing = sorted(set(old) - set(new))
            if missing and not accept_rebase:
                rep.errors.append(f"{name}: {len(missing)} periodos gravados sumiram da fonte (ex.: {missing[0]})")
            old_changes = []
            for ps, value in old.items():
                if ps not in new:
                    continue
                delta = abs(new[ps] - value)
                if _months_between(ps, latest_new) >= REBASE_AGE_MONTHS:
                    if delta > REBASE_TOLERANCE_MM:
                        old_changes.append(ps)
                elif delta > 0:
                    rep.revised_recent += 1
            if old_changes and not accept_rebase:
                rep.errors.append(
                    f"{name}: {len(old_changes)} periodos antigos mudaram > {REBASE_TOLERANCE_MM:.0f} mm "
                    f"(ex.: {old_changes[0]}); possivel nova versao/troca de datum - reexecute manualmente com accept_rebase"
                )
        rep.new_rows = len(set(new) - set(old))
        reports[series] = rep
    for series in old_by:
        if series not in new_by and not accept_rebase:
            reports[series] = GuardReport(errors=[f"{'/'.join(series)}: serie gravada sumiu da fonte"])
    return reports


def freshness(records: list[dict[str, Any]], today: date) -> Optional[str]:
    days = [r["period_start"] for r in records if r["source_key"] == CU_KEY]
    if not days:
        return "frescor: nenhuma amostra do CU"
    last = date.fromisoformat(max(days))
    age = (today - last).days
    if age > FRESHNESS_DAYS:
        return f"frescor: ultima amostra do CU em {last.isoformat()} ({age} dias > {FRESHNESS_DAYS})"
    return None


__all__ = [
    "Built", "GuardReport", "build_cu", "build_psmsl", "build_uhslc", "build_gnss", "build_regional", "guard",
    "freshness", "key_of", "series_key", "ols_ar1", "gnss_qc", "haversine_km", "daily_steps", "annual_steps",
    "NGL_MIDAS_URL", "tenv3_url",
]
