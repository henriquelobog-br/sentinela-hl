"""Monta registros, aplica as travas contra o banco e calcula a verificacao cruzada (avisos)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from email.utils import parsedate_to_datetime
from typing import Any, Optional

from .fetch import Fetched
from .parse import EnsoContractError, SeasonValue, parse_cpc_oisst, parse_cpc_seasonal, parse_psl_monthly, running_mean_3
from .sources import ONI, OISST, PSL, RONI, SOURCES, EnsoSource

PROVISIONAL_SEASONS = 3
# Valores com mais de 4 estacoes de idade nao deveriam mudar (o CPC revisa ate ~2 meses).
REBASE_AGE_MONTHS = 4
REBASE_TOLERANCE = 0.15
# Limiares de aviso (verificacao cruzada nas ultimas 12 estacoes; ver plano-enso-oni.md).
CROSSCHECK_WINDOW = 12
CROSSCHECK_LIMITS = {PSL.series_key: 0.25, OISST.series_key: 0.60, RONI.series_key: 1.00}


@dataclass
class SeriesResult:
    source: EnsoSource
    values: list[SeasonValue]
    fetched: Fetched


@dataclass
class GuardReport:
    errors: list[str] = field(default_factory=list)
    revised_recent: int = 0
    new_rows: int = 0


def parse_source(source: EnsoSource, fetched: Fetched, *, today: date) -> SeriesResult:
    if source.kind == "cpc_seasonal":
        values = parse_cpc_seasonal(fetched.text, with_total=source is ONI)
    elif source.kind == "psl_monthly":
        values = running_mean_3(parse_psl_monthly(fetched.text))
    elif source.kind == "cpc_oisst_monthly":
        values = running_mean_3(parse_cpc_oisst(fetched.text))
    else:  # pragma: no cover - catalogo fixo
        raise EnsoContractError(f"tipo de fonte desconhecido: {source.kind}")
    if len(values) < source.min_rows:
        raise EnsoContractError(f"{source.series_key}: {len(values)} estacoes (< {source.min_rows})")
    last = values[-1]
    if (last.year, last.month) > (today.year, today.month):
        raise EnsoContractError(f"{source.series_key}: estacao no futuro ({last.center_month})")
    return SeriesResult(source, values, fetched)


def _iso_last_modified(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    try:
        return parsedate_to_datetime(raw).isoformat()
    except (TypeError, ValueError):
        return None


def records(result: SeriesResult) -> list[dict[str, Any]]:
    src, n = result.source, len(result.values)
    out = []
    for i, v in enumerate(result.values):
        out.append(
            {
                "series_key": src.series_key,
                "center_month": v.center_month,
                "season_code": v.season_code,
                "season_year": v.year,
                "anomaly": v.anomaly,
                "sst_total": v.sst_total,
                "monthly_anomaly": v.monthly_anomaly,
                "sst_product": src.sst_product,
                "base_period": src.base_period,
                "derivation": src.derivation,
                "source_url": src.url,
                "source_sha256": result.fetched.sha256,
                "source_last_modified": _iso_last_modified(result.fetched.last_modified),
                "is_provisional": i >= n - PROVISIONAL_SEASONS,
            }
        )
    return out


def _months_between(a: str, b: str) -> int:
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def guard(result: SeriesResult, existing: dict[str, float], *, accept_rebase: bool) -> GuardReport:
    """Trava fail-closed: serie nao pode retroceder; historico antigo nao pode mudar sem accept_rebase."""
    rep = GuardReport()
    key = result.source.series_key
    new = {v.center_month: v.anomaly for v in result.values}
    latest_new = max(new)
    if existing:
        latest_old = max(existing)
        if latest_new < latest_old:
            rep.errors.append(f"{key}: fonte retrocedeu ({latest_new} < gravado {latest_old})")
        missing = sorted(set(existing) - set(new))
        if missing and not accept_rebase:
            rep.errors.append(f"{key}: {len(missing)} estacoes gravadas sumiram da fonte (ex.: {missing[0]})")
        old_changes = []
        for cm, old in existing.items():
            if cm not in new:
                continue
            delta = abs(new[cm] - old)
            if _months_between(cm, latest_new) >= REBASE_AGE_MONTHS:
                if delta > REBASE_TOLERANCE:
                    old_changes.append(cm)
            elif delta > 0:
                rep.revised_recent += 1
        if old_changes and not accept_rebase:
            rep.errors.append(
                f"{key}: {len(old_changes)} estacoes antigas mudaram > {REBASE_TOLERANCE} C "
                f"(ex.: {old_changes[0]}); possivel troca de base/versao - reexecute manualmente com accept_rebase"
            )
    rep.new_rows = len(set(new) - set(existing))
    return rep


def crosscheck(results: dict[str, SeriesResult]) -> list[str]:
    """Avisos (nao bloqueiam): diferenca vs ONI nas ultimas estacoes comuns."""
    warnings: list[str] = []
    oni = results.get(ONI.series_key)
    if oni is None:
        return warnings
    ref = {v.center_month: v.anomaly for v in oni.values}
    recent = sorted(ref)[-CROSSCHECK_WINDOW:]
    for key, limit in CROSSCHECK_LIMITS.items():
        other = results.get(key)
        if other is None:
            continue
        values = {v.center_month: v.anomaly for v in other.values}
        diffs = [(cm, values[cm] - ref[cm]) for cm in recent if cm in values]
        worst = max(diffs, key=lambda d: abs(d[1]), default=None)
        if worst is not None and abs(worst[1]) > limit:
            warnings.append(f"crosscheck {key} vs ONI: |dif| {abs(worst[1]):.2f} C > {limit:.2f} em {worst[0]}")
    return warnings


__all__ = ["SOURCES", "SeriesResult", "GuardReport", "parse_source", "records", "guard", "crosscheck"]
