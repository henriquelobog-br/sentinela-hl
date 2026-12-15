"""Monta os registros (TNA/TSA do PSL e AMOC do RAPID) e aplica as travas contra o que ja esta gravado."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from email.utils import parsedate_to_datetime
from typing import Any, Optional

from .fetch import Fetched
from .parse import PslSeries, RapidRelease
from .sources import BASE_PERIOD, RAPID_KEY, SST_PRODUCT, SST_URLS

SST_PROVISIONAL_MONTHS = 3  # HadISST quase em tempo real: os ultimos meses podem ser revisados
REBASE_AGE_MONTHS = 24
TOL_SST = 0.05  # degC em meses com >= 24 meses de idade (troca de base deslocaria tudo em ~0,1-0,4)
TOL_RAPID_SV = 0.5  # Sv por mes entre versoes (erro RMS anual 0,9 Sv; 10 dias 1,5 Sv - README_ERROR)
TOL_RAPID_FRACTION = 0.10  # fracao maxima de meses alterados numa versao nova sem revisao humana
SAME_VERSION_EPS = 0.001  # mesma versao do RAPID nao pode mudar valores
CHANGE_EPS = 0.005  # abaixo disso e arredondamento
FRESHNESS_DAYS = {RAPID_KEY: 1000, "PSL_TNA": 120, "PSL_TSA": 120}  # RAPID hoje: ~760 dias (serie historica)

AMOC_COLUMNS = (
    "series_key", "obs_month", "obs_mid_date", "amoc_sv", "florida_straits_sv", "ekman_sv", "umo_sv",
    "source_version", "source_doi", "source_url", "source_sha256", "layers_sha256", "source_last_modified",
    "is_provisional",
)
SST_COLUMNS = (
    "index_key", "obs_month", "anomaly_c", "sst_product", "base_period", "source_url", "source_sha256",
    "source_last_modified", "is_provisional",
)
RAPID_VALUES = ("amoc_sv", "florida_straits_sv", "ekman_sv", "umo_sv")


@dataclass
class GuardReport:
    errors: list[str] = field(default_factory=list)
    new_rows: int = 0
    revised: int = 0
    max_change: float = 0.0


def iso_last_modified(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    try:
        return parsedate_to_datetime(raw).isoformat()
    except (TypeError, ValueError):
        return None


def months_between(a: str, b: str) -> int:
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def build_sst(series: PslSeries, fetched: Fetched) -> list[dict[str, Any]]:
    months = sorted(series.values)
    last = months[-1]
    return [
        {
            "index_key": series.key,
            "obs_month": m,
            "anomaly_c": round(series.values[m], 3),
            "sst_product": SST_PRODUCT,
            "base_period": BASE_PERIOD,
            "source_url": SST_URLS[series.key],
            "source_sha256": fetched.sha256,
            "source_last_modified": iso_last_modified(fetched.last_modified),
            "is_provisional": months_between(m, last) < SST_PROVISIONAL_MONTHS,
        }
        for m in months
    ]


def build_rapid(release: RapidRelease, transports: Fetched, layers: Fetched) -> list[dict[str, Any]]:
    """Versao inteira do RAPID; is_provisional = false (a serie e versionada; revisoes vao para a tabela de revisoes)."""
    out = []
    for i, month in enumerate(release.months):
        rec = {
            "series_key": RAPID_KEY,
            "obs_month": month,
            "obs_mid_date": release.mid_dates[i],
            "source_version": release.version,
            "source_doi": release.doi,
            "source_url": transports.url,
            "source_sha256": transports.sha256,
            "layers_sha256": layers.sha256,
            "source_last_modified": iso_last_modified(transports.last_modified),
            "is_provisional": False,
        }
        for col in RAPID_VALUES:
            rec[col] = round(release.columns[col][i], 4)
        out.append(rec)
    return out


def guard_sst(records: list[dict[str, Any]], existing: dict[tuple[str, str], float], *, accept_rebase: bool) -> dict[str, GuardReport]:
    """existing: (index_key, obs_month) -> anomalia gravada. Falha fechada por serie."""
    new_by: dict[str, dict[str, float]] = {}
    for r in records:
        new_by.setdefault(r["index_key"], {})[r["obs_month"]] = r["anomaly_c"]
    old_by: dict[str, dict[str, float]] = {}
    for (key, month), v in existing.items():
        old_by.setdefault(key, {})[month] = v
    reports: dict[str, GuardReport] = {}
    for key, new in new_by.items():
        rep = GuardReport()
        old = old_by.get(key, {})
        latest = max(new)
        if old:
            if latest < max(old):
                rep.errors.append(f"{key}: fonte retrocedeu ({latest} < gravado {max(old)})")
            missing = sorted(set(old) - set(new))
            if missing and not accept_rebase:
                rep.errors.append(f"{key}: {len(missing)} meses gravados sumiram da fonte (ex.: {missing[0]})")
            old_changes = []
            for month, prev in old.items():
                if month not in new:
                    continue
                delta = abs(new[month] - prev)
                rep.max_change = max(rep.max_change, delta)
                if months_between(month, latest) >= REBASE_AGE_MONTHS:
                    if delta > TOL_SST:
                        old_changes.append(month)
                elif delta > CHANGE_EPS:
                    rep.revised += 1
            if old_changes and not accept_rebase:
                rep.errors.append(
                    f"{key}: {len(old_changes)} meses antigos mudaram mais de {TOL_SST} degC (ex.: {sorted(old_changes)[0]}); "
                    "possivel troca de periodo-base/reprocessamento - reexecute manualmente com accept_rebase apos revisar"
                )
        rep.new_rows = len(set(new) - set(old))
        reports[key] = rep
    for key in old_by:
        if key not in new_by and not accept_rebase:
            reports[key] = GuardReport(errors=[f"{key}: serie gravada sumiu da fonte"])
    return reports


def guard_rapid(records: list[dict[str, Any]], existing: dict[str, dict[str, Any]], *, accept_rebase: bool) -> GuardReport:
    """existing: obs_month -> {amoc_sv, florida_straits_sv, ekman_sv, umo_sv, source_version}.

    Versao nova do RAPID recalcula tudo: bloqueia (sem accept_rebase) se algum mes mudar mais de 0,5 Sv ou se
    mais de 10 % dos meses mudarem. A mesma versao nao pode mudar nada. A fonte nao pode perder meses nem retroceder.
    """
    rep = GuardReport()
    new = {r["obs_month"]: r for r in records}
    if not existing:
        rep.new_rows = len(new)
        return rep
    version = records[0]["source_version"]
    old_versions = sorted({v["source_version"] for v in existing.values()})
    if max(new) < max(existing):
        rep.errors.append(f"{RAPID_KEY}: fonte retrocedeu ({max(new)} < gravado {max(existing)})")
    missing = sorted(set(existing) - set(new))
    if missing and not accept_rebase:
        rep.errors.append(f"{RAPID_KEY}: {len(missing)} meses gravados sumiram da versao {version} (ex.: {missing[0]})")
    changed = 0
    for month, prev in existing.items():
        if month not in new:
            continue
        delta = max(abs(new[month][c] - prev[c]) for c in RAPID_VALUES)
        rep.max_change = max(rep.max_change, delta)
        if delta > CHANGE_EPS:
            changed += 1
    rep.revised = changed
    rep.new_rows = len(set(new) - set(existing))
    common = len(set(new) & set(existing)) or 1
    if old_versions == [version]:
        if rep.max_change > SAME_VERSION_EPS and not accept_rebase:
            rep.errors.append(f"{RAPID_KEY}: a mesma versao {version} mudou valores (max {rep.max_change:.3f} Sv) - revisar")
    elif not accept_rebase and (rep.max_change > TOL_RAPID_SV or changed / common > TOL_RAPID_FRACTION):
        rep.errors.append(
            f"{RAPID_KEY}: versao nova {version} (gravada: {','.join(old_versions)}) muda {changed} de {common} meses, "
            f"max {rep.max_change:.2f} Sv (limites {TOL_RAPID_SV} Sv / {int(TOL_RAPID_FRACTION * 100)} %) - "
            "reexecute manualmente com accept_rebase apos revisar"
        )
    return rep


def freshness(records: list[dict[str, Any]], today: date) -> list[str]:
    out = []
    for key, limit in FRESHNESS_DAYS.items():
        months = [r["obs_month"] for r in records if key in (r.get("series_key"), r.get("index_key"))]
        if not months:
            continue
        age = (today - date.fromisoformat(max(months))).days
        if age > limit:
            out.append(f"frescor: {key} ultimo mes {max(months)[:7]} ({age} dias > {limit})")
    return out


__all__ = [
    "GuardReport", "build_sst", "build_rapid", "guard_sst", "guard_rapid", "freshness", "iso_last_modified",
    "months_between", "AMOC_COLUMNS", "SST_COLUMNS",
]
