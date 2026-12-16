"""Monta os registros (serie anual por oceano, top 10 paises, estoques) e aplica a trava de revisao."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from .parse import Aggregate, FisheriesContractError, StockRow
from .sources import (
    AREA_CODES,
    AREA_TO_SERIES,
    FAO_LICENSE,
    MAX_WORLD_T,
    SERIES_KEYS,
    TOP_N,
    WORLD,
    release_url,
)

ANNUAL_COLUMNS = (
    "series_key", "obs_year", "catch_t", "imputed_t", "estimated_t",
    "source_release", "source_url", "source_license", "source_sha256",
)
AREA_COLUMNS = (
    "fao_area", "obs_year", "catch_t", "imputed_t", "estimated_t",
    "source_release", "source_url", "source_license", "source_sha256",
)
TOP_COLUMNS = (
    "obs_year", "rank", "country_un", "country_iso3", "country_name_en", "catch_t", "imputed_t",
    "estimated_t", "world_marine_t", "source_release", "source_url", "source_license", "source_sha256",
)
STOCK_COLUMNS = (
    "obs_year", "method", "sustainable_pct", "overfished_pct", "source_edition", "source_url", "quote",
    "source_sha256",
)
CHANGE_EPS = 0.5  # toneladas: qualquer mudanca >= 0,5 t e revisao (registrada pelo trigger da 059)
REBASE_REL = 0.02  # mudanca > 2% ...
REBASE_ABS_T = 10_000.0  # ... e > 10 mil t num valor ja gravado bloqueia sem --accept-rebase
AREA_SUM_TOL_T = 1.0  # soma das 19 areas x linha WORLD (arredondamento a 0,001 t por linha)
SERIES_KEY = ("series_key", "obs_year")
AREA_KEY = ("fao_area", "obs_year")


@dataclass
class GuardReport:
    errors: list[str] = field(default_factory=list)
    new_rows: int = 0
    revised: int = 0
    large: int = 0
    max_rel: float = 0.0


def _prov(release: str, sha256: str) -> dict[str, Any]:
    return {"source_release": release, "source_url": release_url(release), "source_license": FAO_LICENSE,
            "source_sha256": sha256}


def build_annual(agg: Aggregate, release: str, sha256: str) -> list[dict[str, Any]]:
    sums: dict[tuple[str, int], list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    for r in agg.areas:
        for key in (AREA_TO_SERIES[r.area], WORLD):
            acc = sums[(key, r.year)]
            acc[0] += r.catch_t
            acc[1] += r.imputed_t
            acc[2] += r.estimated_t
    out = []
    for (key, year), (c, i, e) in sorted(sums.items(), key=lambda kv: (SERIES_KEYS.index(kv[0][0]), kv[0][1])):
        if not 0 <= c <= MAX_WORLD_T:
            raise FisheriesContractError(f"{key} {year}: captura fora da faixa")
        out.append({"series_key": key, "obs_year": year, "catch_t": round(c, 3), "imputed_t": round(i, 3),
                    "estimated_t": round(e, 3)} | _prov(release, sha256))
    years = sorted({r["obs_year"] for r in out if r["series_key"] == WORLD})
    if years != list(range(years[0], years[-1] + 1)):
        raise FisheriesContractError("serie mundial com ano faltando")
    return out


def build_area(agg: Aggregate, annual: list[dict[str, Any]], release: str, sha256: str) -> list[dict[str, Any]]:
    """Uma linha por (area, ano) com registro na FAO. Area sem registro num ano fica AUSENTE (nunca zero).
    Antes de devolver, confere ano a ano: soma das areas == linha WORLD (tolerancia AREA_SUM_TOL_T)."""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for r in sorted(agg.areas, key=lambda a: (AREA_CODES.index(a.area) if a.area in AREA_CODES else -1, a.year)):
        if r.area not in AREA_CODES:
            raise FisheriesContractError(f"area {r.area}: fora das 19 areas marinhas")
        if (r.area, r.year) in seen:
            raise FisheriesContractError(f"area {r.area} {r.year}: linha duplicada")
        seen.add((r.area, r.year))
        if not 0 <= r.catch_t <= MAX_WORLD_T:
            raise FisheriesContractError(f"area {r.area} {r.year}: captura fora da faixa")
        out.append({"fao_area": r.area, "obs_year": r.year, "catch_t": round(r.catch_t, 3),
                    "imputed_t": round(r.imputed_t, 3), "estimated_t": round(r.estimated_t, 3)}
                   | _prov(release, sha256))
    world = {r["obs_year"]: r["catch_t"] for r in annual if r["series_key"] == WORLD}
    sums: dict[int, float] = defaultdict(float)
    for r in out:
        sums[r["obs_year"]] += r["catch_t"]
    if set(sums) != set(world):
        raise FisheriesContractError("areas x WORLD: anos diferentes")
    for year, total in sorted(world.items()):
        if abs(sums[year] - total) > AREA_SUM_TOL_T:
            raise FisheriesContractError(f"areas x WORLD {year}: soma {sums[year]:.3f} != {total:.3f}")
    return out


def build_top(agg: Aggregate, annual: list[dict[str, Any]], release: str, sha256: str) -> list[dict[str, Any]]:
    year = agg.last_year
    world = next(r["catch_t"] for r in annual if r["series_key"] == WORLD and r["obs_year"] == year)
    ranked = sorted((c for c in agg.countries if c.year == year), key=lambda c: (-c.catch_t, c.un_code))[:TOP_N]
    if len(ranked) < TOP_N:
        raise FisheriesContractError(f"menos de {TOP_N} paises em {year}")
    if sum(c.catch_t for c in ranked) > world + 1:
        raise FisheriesContractError("top 10 maior que o total mundial")
    return [
        {"obs_year": year, "rank": n, "country_un": c.un_code, "country_iso3": c.iso3 or None,
         "country_name_en": c.name, "catch_t": c.catch_t, "imputed_t": c.imputed_t, "estimated_t": c.estimated_t,
         "world_marine_t": world} | _prov(release, sha256)
        for n, c in enumerate(ranked, start=1)
    ]


def build_stock(rows: list[StockRow], sha256: str) -> list[dict[str, Any]]:
    return [
        {"obs_year": r.year, "method": r.method, "sustainable_pct": r.sustainable_pct,
         "overfished_pct": round(100.0 - r.sustainable_pct, 1), "source_edition": r.edition, "source_url": r.url,
         "quote": r.quote, "source_sha256": sha256}
        for r in rows
    ]


def guard(records: list[dict[str, Any]], existing: dict[tuple[str, int], float], *,
          accept_rebase: bool, key: tuple[str, str] = SERIES_KEY) -> GuardReport:
    """existing: (chave, obs_year) -> catch_t gravado. Mudanca grande bloqueia sem --accept-rebase.
    key: SERIES_KEY (serie por oceano, 059) ou AREA_KEY (por area, 060); mesma regra nos dois."""
    rep = GuardReport()
    new = {(r[key[0]], r[key[1]]): r["catch_t"] for r in records}
    for key, old in sorted(existing.items()):
        if key not in new:
            rep.errors.append(f"{key[0]} {key[1]}: valor gravado sumiu da fonte")
            continue
        delta = abs(new[key] - old)
        if delta >= CHANGE_EPS:
            rep.revised += 1
            rel = delta / old if old > 0 else 1.0
            rep.max_rel = max(rep.max_rel, rel)
            if rel > REBASE_REL and delta > REBASE_ABS_T:
                rep.large += 1
    rep.new_rows = len(set(new) - set(existing))
    if rep.large and not accept_rebase:
        rep.errors.append(f"{rep.large} valor(es) ja gravado(s) mudariam mais de {REBASE_REL:.0%} "
                          f"(max {rep.max_rel:.1%}); so com --accept-rebase apos revisao humana")
    return rep


def expected_last_year(today: date) -> int:
    """A FAO publica com ~2 anos de atraso (2026.1.0 em 30/03/2026 traz ate 2024; a 2025.1.0 saiu so em
    setembro). Aviso a partir de outubro se o ano t-2 ainda nao chegou."""
    return today.year - 2 if today.month >= 10 else today.year - 3


def freshness(agg: Aggregate, today: date) -> list[str]:
    exp = expected_last_year(today)
    return [f"FAO: ultimo ano {agg.last_year}, esperado {exp} (edicao nova ainda nao publicada?)"] \
        if agg.last_year < exp else []
