"""Monta os registros de OHC, aplica as travas contra o banco e calcula a verificacao cruzada (avisos)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, Optional

from .fetch import Fetched
from .parse import (
    BASELINE_MEAN_LIMIT,
    OhcContractError,
    baseline_mean,
    check_quarters,
    parse_jma,
    parse_ncei,
    stitch_annual_2000,
)
from .sources import (
    BASINS,
    FROZEN_SHA256,
    JMA_KEY,
    JMA_METHOD,
    JMA_REFERENCE,
    JMA_URL,
    LAYERS,
    NCEI_KEY,
    NCEI_METHOD,
    NCEI_REFERENCE,
    SEGMENT_FROZEN,
    SEGMENT_JMA,
    SEGMENT_QUARTER,
    SEGMENT_YEARLY,
    ncei_files,
)

PROVISIONAL_QUARTERS = 4
PROVISIONAL_YEARS = 1
JUMP_BLOCK = 8.0  # |delta| anual que bloqueia (observado: max 3,82 em 2002, Mundo 0-2000)
JUMP_WARN = 5.0
REBASE_TOLERANCE = 0.5  # 10^22 J (~1 erro-padrao medio)
REBASE_AGE_MONTHS = {"quarter": 12, "annual": 24}
FRESHNESS_DAYS = 200  # atraso observado ~98 d + 1 trimestre
REFERENCE = (1991, 2020)  # base de exibicao do site
CROSSCHECK_FROM = 2005
CROSSCHECK_MAX_DIFF = 3.0  # observado 0-2000: 1,98
CROSSCHECK_TREND_REL = 0.25  # observado 0-2000: 6,8 %

Key = tuple[str, str, str, str, str]  # source_key, basin, layer, period_type, period_start


@dataclass
class Built:
    records: list[dict[str, Any]] = field(default_factory=list)
    rebase_errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    info: list[str] = field(default_factory=list)


@dataclass
class GuardReport:
    errors: list[str] = field(default_factory=list)
    new_rows: int = 0
    revised_recent: int = 0


def _iso_last_modified(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    try:
        return parsedate_to_datetime(raw).isoformat()
    except (TypeError, ValueError):
        return None


def _base(series: tuple[str, str, str, str], fetched: Fetched) -> dict[str, Any]:
    source_key, basin, layer, period_type = series
    ncei = source_key == NCEI_KEY
    return {
        "source_key": source_key,
        "basin": basin,
        "layer": layer,
        "period_type": period_type,
        "reference_period": NCEI_REFERENCE if ncei else JMA_REFERENCE,
        "method_ref": NCEI_METHOD if ncei else JMA_METHOD,
        "source_url": fetched.url,
        "source_sha256": fetched.sha256,
        "source_last_modified": _iso_last_modified(fetched.last_modified),
    }


def _ncei_values(row) -> dict[str, Any]:
    return {
        "value_1e22j": row.wo,
        "stderr_1e22j": row.wo_se,
        "ci95_1e22j": None,
        "nh_1e22j": row.nh,
        "nh_stderr_1e22j": row.nh_se,
        "sh_1e22j": row.sh,
        "sh_stderr_1e22j": row.sh_se,
    }


def build_ncei(files: dict[str, Fetched]) -> Built:
    """files: url -> Fetched (todas as 44 URLs do NCEI). Erros de contrato levantam OhcContractError."""
    out = Built()
    for basin in BASINS:
        for layer in LAYERS:
            spec = ncei_files(basin, layer)
            label = f"NCEI {basin} {layer}"
            annual_f = files[spec.annual_url]
            yearly = parse_ncei(annual_f.text, label=f"{label} anual", basin=basin)
            if spec.frozen_url:
                frozen_f = files[spec.frozen_url]
                frozen = parse_ncei(frozen_f.text, label=f"{label} congelado", basin=basin)
                if frozen_f.sha256 != FROZEN_SHA256[basin]:
                    out.rebase_errors.append(
                        f"{label}: arquivo congelado 1955-2010 mudou (sha256 {frozen_f.sha256[:12]}); "
                        "possivel reprocessamento/troca de base - revisar e reexecutar com accept_rebase"
                    )
                mean = baseline_mean(frozen)
                stitched, diff_2010 = stitch_annual_2000(frozen, yearly, label=label)
                out.info.append(f"{label}: costura 1955-2004 congelado + 2005-{yearly[-1].year} vivo; 2010 vivo-congelado {diff_2010:+.3f}")
                annual = [(r, frozen_f if from_frozen else annual_f, SEGMENT_FROZEN if from_frozen else SEGMENT_YEARLY)
                          for r, from_frozen in stitched]
            else:
                if yearly[0].year != 1955:
                    raise OhcContractError(f"{label}: arquivo anual deveria comecar em 1955")
                mean = baseline_mean(yearly)
                annual = [(r, annual_f, SEGMENT_YEARLY) for r in yearly]
            if abs(mean) > BASELINE_MEAN_LIMIT:
                raise OhcContractError(f"{label}: media 1955-2006 = {mean:+.2f} (esperado ~0; base mudou?)")
            values = [r.wo for r, _, _ in annual]
            for (r, _, _), prev in zip(annual[1:], values[:-1], strict=True):
                jump = abs(r.wo - prev)
                if jump > JUMP_BLOCK:
                    raise OhcContractError(f"{label}: salto anual {jump:.2f} em {r.year} (> {JUMP_BLOCK})")
                if jump > JUMP_WARN:
                    out.warnings.append(f"{label}: salto anual {jump:.2f} em {r.year}")
            series = (NCEI_KEY, basin, layer, "annual")
            last_year = annual[-1][0].year
            for r, f, segment in annual:
                rec = _base(series, f) | _ncei_values(r)
                rec |= {
                    "period_start": f"{r.year:04d}-01-01",
                    "period_label": f"{r.year:04d}",
                    "period_center": round(r.center, 3),
                    "segment": segment,
                    "is_provisional": r.year > last_year - PROVISIONAL_YEARS,
                }
                out.records.append(rec)

            quarters = {q: parse_ncei(files[u].text, label=f"{label} T{q}", basin=basin, quarter=q) for q, u in spec.quarter_urls.items()}
            check_quarters(quarters, [r for r, _, _ in annual], label=label)
            flat = sorted(((r.year, q, r) for q, rows in quarters.items() for r in rows), key=lambda t: (t[0], t[1]))
            for (y0, q0, _), (y1, q1, _) in zip(flat, flat[1:], strict=False):
                if (y1 * 4 + q1) - (y0 * 4 + q0) != 1:
                    raise OhcContractError(f"{label}: lacuna trimestral entre {y0}T{q0} e {y1}T{q1}")
            qseries = (NCEI_KEY, basin, layer, "quarter")
            n = len(flat)
            for i, (year, q, r) in enumerate(flat):
                rec = _base(qseries, files[spec.quarter_urls[q]]) | _ncei_values(r)
                rec |= {
                    "period_start": f"{year:04d}-{3 * (q - 1) + 1:02d}-01",
                    "period_label": f"{year:04d}Q{q}",
                    "period_center": round(r.center, 3),
                    "segment": SEGMENT_QUARTER,
                    "is_provisional": i >= n - PROVISIONAL_QUARTERS,
                }
                out.records.append(rec)
    return out


def build_jma(fetched: Fetched) -> list[dict[str, Any]]:
    rows = parse_jma(fetched.text)
    last = rows[-1].year
    out = []
    for layer, attr, ci in (("0-700", "a700", False), ("0-2000", "a2000", True)):
        series = (JMA_KEY, "world", layer, "annual")
        for r in rows:
            rec = _base(series, fetched)
            rec |= {
                "value_1e22j": getattr(r, attr),
                "stderr_1e22j": None,
                "ci95_1e22j": r.e2000 if ci else None,
                "nh_1e22j": None,
                "nh_stderr_1e22j": None,
                "sh_1e22j": None,
                "sh_stderr_1e22j": None,
                "period_start": f"{r.year:04d}-01-01",
                "period_label": f"{r.year:04d}",
                "period_center": float(r.year) + 0.5,
                "segment": SEGMENT_JMA,
                "is_provisional": r.year > last - PROVISIONAL_YEARS,
            }
            out.append(rec)
    return out


def key_of(rec: dict[str, Any]) -> Key:
    return (rec["source_key"], rec["basin"], rec["layer"], rec["period_type"], rec["period_start"])


def _months_between(a: str, b: str) -> int:
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def guard(records: list[dict[str, Any]], existing: dict[Key, float], *, accept_rebase: bool) -> dict[tuple[str, str, str, str], GuardReport]:
    """Trava fail-closed por serie: nao pode retroceder; historico antigo nao muda sem accept_rebase."""
    new_by: dict[tuple[str, str, str, str], dict[str, float]] = {}
    for rec in records:
        new_by.setdefault(key_of(rec)[:4], {})[rec["period_start"]] = rec["value_1e22j"]
    old_by: dict[tuple[str, str, str, str], dict[str, float]] = {}
    for k, v in existing.items():
        old_by.setdefault(k[:4], {})[k[4]] = v
    reports: dict[tuple[str, str, str, str], GuardReport] = {}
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
                if _months_between(ps, latest_new) >= REBASE_AGE_MONTHS[series[3]]:
                    if delta > REBASE_TOLERANCE:
                        old_changes.append(ps)
                elif delta > 0:
                    rep.revised_recent += 1
            if old_changes and not accept_rebase:
                rep.errors.append(
                    f"{name}: {len(old_changes)} periodos antigos mudaram > {REBASE_TOLERANCE} x10^22 J "
                    f"(ex.: {old_changes[0]}); possivel troca de base/versao - reexecute manualmente com accept_rebase"
                )
        rep.new_rows = len(set(new) - set(old))
        reports[series] = rep
    for series in old_by:
        if series not in new_by and not accept_rebase:
            reports[series] = GuardReport(errors=[f"{'/'.join(series)}: serie gravada sumiu da fonte"])
    return reports


def _annual(records: list[dict[str, Any]], source: str, layer: str) -> dict[int, float]:
    return {
        int(r["period_label"]): r["value_1e22j"]
        for r in records
        if r["source_key"] == source and r["basin"] == "world" and r["layer"] == layer and r["period_type"] == "annual"
    }


def _rereference(series: dict[int, float]) -> dict[int, float]:
    ref = [series[y] for y in range(REFERENCE[0], REFERENCE[1] + 1) if y in series]
    if len(ref) != REFERENCE[1] - REFERENCE[0] + 1:
        raise OhcContractError("periodo de referencia 1991-2020 incompleto")
    mean = sum(ref) / len(ref)
    return {y: v - mean for y, v in series.items()}


def ols_slope_per_decade(points: dict[int, float]) -> float:
    xs = sorted(points)
    n = len(xs)
    mx = sum(xs) / n
    my = sum(points[x] for x in xs) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    return 10 * sum((x - mx) * (points[x] - my) for x in xs) / sxx


def crosscheck(records: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """(info, avisos) NCEI x JMA no Mundo, re-referenciados a 1991-2020. Nunca bloqueia."""
    info: list[str] = []
    warnings: list[str] = []
    for layer in LAYERS:
        ncei = _annual(records, NCEI_KEY, layer)
        jma = _annual(records, JMA_KEY, layer)
        if not ncei or not jma:
            continue
        n_ref, j_ref = _rereference(ncei), _rereference(jma)
        common = [y for y in sorted(n_ref) if y in j_ref and y >= CROSSCHECK_FROM]
        diffs = [j_ref[y] - n_ref[y] for y in common]
        rmsd = (sum(d * d for d in diffs) / len(diffs)) ** 0.5
        worst = max(zip(common, diffs, strict=True), key=lambda t: abs(t[1]))
        tn = ols_slope_per_decade({y: ncei[y] for y in common})
        tj = ols_slope_per_decade({y: jma[y] for y in common})
        last = common[-1]
        info.append(
            f"crosscheck mundo {layer} ref 1991-2020 {CROSSCHECK_FROM}-{last}: RMSD {rmsd:.2f} max|dif| {abs(worst[1]):.2f} "
            f"({worst[0]}); tendencia NCEI {tn:.2f} JMA {tj:.2f} x10^22 J/decada; {last}: NCEI {n_ref[last]:+.2f} JMA {j_ref[last]:+.2f}"
        )
        if abs(worst[1]) > CROSSCHECK_MAX_DIFF:
            warnings.append(f"crosscheck {layer}: |JMA-NCEI| {abs(worst[1]):.2f} > {CROSSCHECK_MAX_DIFF} em {worst[0]}")
        if tj and abs(tn - tj) / abs(tj) > CROSSCHECK_TREND_REL:
            warnings.append(f"crosscheck {layer}: tendencias divergem {abs(tn - tj) / abs(tj):.0%} (> {CROSSCHECK_TREND_REL:.0%})")
    return info, warnings


def quarter_end(period_start: str) -> date:
    y, m = int(period_start[:4]), int(period_start[5:7])
    nxt = date(y + (m + 3 > 12), (m + 3 - 1) % 12 + 1, 1)
    return nxt - timedelta(days=1)


def freshness(records: list[dict[str, Any]], today: date) -> Optional[str]:
    starts = [r["period_start"] for r in records if r["source_key"] == NCEI_KEY and r["basin"] == "world" and r["period_type"] == "quarter"]
    if not starts:
        return "frescor: nenhum trimestre do NCEI"
    end = quarter_end(max(starts))
    age = (today - end).days
    if age > FRESHNESS_DAYS:
        return f"frescor: ultimo trimestre do NCEI terminou em {end.isoformat()} ({age} dias > {FRESHNESS_DAYS})"
    return None


__all__ = [
    "Built", "GuardReport", "build_ncei", "build_jma", "guard", "crosscheck", "freshness", "key_of",
    "quarter_end", "ols_slope_per_decade", "JMA_URL",
]
