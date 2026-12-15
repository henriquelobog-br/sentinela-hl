"""Monta os registros anuais (GRIIDC 1985-2014 + NOAA 2015+) e aplica a trava contra o que ja esta gravado."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from .parse import GriidcRow, NoaaRow
from .sources import (
    GRIIDC_DATASET_URL,
    GRIIDC_DOI,
    GRIIDC_LICENSE,
    NOAA_LICENSE,
    SYSTEM_KEY,
)

ANNUAL_COLUMNS = (
    "system_key", "obs_year", "area_km2", "published_value", "published_unit", "km2_converted", "mapping_dates",
    "source_kind", "source_url", "source_doi", "source_license", "source_published_on", "source_sha256", "note",
    "is_provisional",
)
CHANGE_EPS = 0.5  # km2 inteiros: qualquer mudanca >= 1 km2 e revisao


@dataclass
class GuardReport:
    errors: list[str] = field(default_factory=list)
    new_rows: int = 0
    revised: int = 0
    max_change: float = 0.0


def build_griidc(rows: list[GriidcRow], sha256: str) -> list[dict[str, Any]]:
    return [
        {
            "system_key": SYSTEM_KEY,
            "obs_year": r.year,
            "area_km2": float(r.area_km2),
            "published_value": float(r.area_km2),
            "published_unit": "km2",
            "km2_converted": False,
            "mapping_dates": r.mapping_dates,
            "source_kind": "GRIIDC_CC0",
            "source_url": GRIIDC_DATASET_URL,
            "source_doi": GRIIDC_DOI,
            "source_license": GRIIDC_LICENSE,
            "source_published_on": None,
            "source_sha256": sha256,
            "note": None,
            "is_provisional": False,
        }
        for r in rows
    ]


def build_noaa(rows: list[NoaaRow], sha256: str) -> list[dict[str, Any]]:
    return [
        {
            "system_key": SYSTEM_KEY,
            "obs_year": r.year,
            "area_km2": float(r.area_km2),
            "published_value": float(r.published_value),
            "published_unit": r.published_unit,
            "km2_converted": r.km2_converted,
            "mapping_dates": None,
            "source_kind": "NOAA_RELEASE",
            "source_url": r.url,
            "source_doi": None,
            "source_license": NOAA_LICENSE,
            "source_published_on": r.published_on,
            "source_sha256": sha256,
            "note": r.note,
            "is_provisional": False,
        }
        for r in rows
    ]


def merge(griidc: list[dict[str, Any]], noaa: list[dict[str, Any]]) -> list[dict[str, Any]]:
    years = [r["obs_year"] for r in griidc] + [r["obs_year"] for r in noaa]
    if len(years) != len(set(years)):
        raise ValueError("ano repetido entre GRIIDC e NOAA")
    return sorted(griidc + noaa, key=lambda r: r["obs_year"])


def guard(records: list[dict[str, Any]], existing: dict[int, float], *, accept_rebase: bool) -> GuardReport:
    """existing: obs_year -> area_km2 gravada. Qualquer valor antigo que mude bloqueia tudo sem --accept-rebase."""
    rep = GuardReport()
    new_years = {r["obs_year"]: r["area_km2"] for r in records}
    for year, old in existing.items():
        if year not in new_years:
            rep.errors.append(f"{SYSTEM_KEY}: ano {year} gravado sumiu da fonte")
            continue
        delta = abs(new_years[year] - old)
        if delta >= CHANGE_EPS:
            rep.revised += 1
            rep.max_change = max(rep.max_change, delta)
    rep.new_rows = len(set(new_years) - set(existing))
    if rep.revised and not accept_rebase:
        rep.errors.append(f"{SYSTEM_KEY}: {rep.revised} ano(s) ja gravado(s) mudariam (max {rep.max_change:.0f} km2); "
                          "so com --accept-rebase apos revisao humana")
    return rep


def freshness(records: list[dict[str, Any]], today: date) -> list[str]:
    """O cruzeiro e em julho e o comunicado sai no inicio de agosto: a partir de setembro espera-se o ano corrente."""
    last = max(r["obs_year"] for r in records)
    expected = today.year if today.month >= 9 else today.year - 1
    return [f"{SYSTEM_KEY}: ultimo ano {last}, esperado {expected} (atualizar data/gulf_noaa_releases.csv por PR)"] if last < expected else []
