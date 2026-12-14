"""CLI diaria da Fase Ondas de Calor Marinhas: estacoes virtuais CRW + ondas de calor OISST + estatistica global do
BAA (so dias novos) + mapa regional de DHW -> Supabase.

Exemplos:
  python -m sentinela.cli.climate_marine_heat_daily --dry-run
  python -m sentinela.cli.climate_marine_heat_daily
  python -m sentinela.cli.climate_marine_heat_daily --parts vs,mhw --dry-run

Ambiente (somente server-side / GitHub Actions; nunca impressos): SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY.
--dry-run nunca grava; se a chave existir, apenas LE o que ja esta gravado (para calcular so o que falta).
As partes sao independentes: a falha de uma nao impede gravar as outras, mas a execucao sai com erro (1).
O historico global desde 1985 e preenchido pelo workflow separado de backfill (climate_marine_heat_backfill).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from sentinela.climate_marine_heat.fetch import (
    Fetched,
    MarineHeatFetcher,
    MarineHeatFetchError,
    NotPublished,
)
from sentinela.climate_marine_heat.parse import (
    MarineHeatContractError,
    oisst_box_means,
    parse_baa_counts,
    parse_dhw_map,
    parse_reef_mask,
)
from sentinela.climate_marine_heat.pipeline import (
    build_mhw,
    build_vs,
    check_mask,
    global_annual,
    global_row,
    map_rows,
    merge_series,
    pct_alert,
    years_to_fetch,
)
from sentinela.climate_marine_heat.sources import (
    BAA_FIRST_DATE,
    BAA_PRODUCT,
    BOXES,
    DHW_PRODUCT,
    REEF_MASK_URL,
    STATIONS,
    crw_daily_url,
    oisst_url,
    vs_url,
)
from sentinela.climate_marine_heat.store import (
    GLOBAL_ANNUAL_TABLE,
    GLOBAL_DAILY_TABLE,
    MAP_TABLE,
    MHW_DAILY_TABLE,
    MHW_EVENTS_TABLE,
    STATIONS_TABLE,
    VS_ANNUAL_TABLE,
    VS_DAILY_TABLE,
    MarineHeatStoreError,
    SupabaseMarineHeatStore,
)

EXIT_OK, EXIT_DATA, EXIT_CONFIG = 0, 1, 2
DATA_ERRORS = (MarineHeatFetchError, MarineHeatContractError, MarineHeatStoreError, ValueError)
PARTS = ("vs", "mhw", "global", "map")
LATEST_LOOKBACK_DAYS = 6


def _redact(text: str, *secrets: str) -> str:
    out = str(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, "[REDACTED]")
    return out


def _parts(value: str) -> tuple[str, ...]:
    parts = tuple(p.strip() for p in value.split(",") if p.strip())
    if not parts or any(p not in PARTS for p in parts):
        raise argparse.ArgumentTypeError(f"partes validas: {','.join(PARTS)}")
    return parts


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Ondas de calor marinhas e branqueamento (CRW + OISST), diario")
    p.add_argument("--dry-run", action="store_true", help="valida e calcula sem gravar no Supabase")
    p.add_argument("--parts", type=_parts, default=PARTS, help="vs,mhw,global,map (padrao: todas)")
    p.add_argument("--global-max-days", type=int, default=10, help="maximo de dias novos do BAA global por execucao")
    return p


def latest_published(fetcher, product: str, today: date) -> tuple[date, Fetched]:
    """Arquivo diario mais recente do CRW (a NOAA publica o dia anterior por volta das 14h UTC)."""
    for back in range(LATEST_LOOKBACK_DAYS + 1):
        day = today - timedelta(days=back)
        try:
            return day, fetcher.fetch(crw_daily_url(product, day))
        except NotPublished:
            continue
    raise MarineHeatFetchError(f"nenhum arquivo {product} publicado nos ultimos {LATEST_LOOKBACK_DAYS} dias")


def load_mask(fetcher, log):
    f = fetcher.fetch(REEF_MASK_URL)
    mask = parse_reef_mask(f.body)
    check_mask(f, mask)
    log(f"fonte mascara CRW sha256={f.sha256[:12]} bytes={len(f.body)} pixels_recife={mask.n_reef}")
    return mask


def main(
    argv: list[str] | None = None,
    *,
    env: dict[str, str] | None = None,
    fetcher: object | None = None,
    store_factory: Callable[[str, str], object] | None = None,
    today: date | None = None,
    out=None,
) -> int:
    env = dict(os.environ) if env is None else env
    out = out or sys.stdout
    service_key = env.get("SUPABASE_SERVICE_ROLE_KEY", "")

    def log(message: str) -> None:
        print(_redact(message, service_key), file=out, flush=True)

    args = _parser().parse_args(argv)
    if not 1 <= args.global_max_days <= 60:
        log("erro_config: --global-max-days deve estar entre 1 e 60")
        return EXIT_CONFIG
    today = today or datetime.now(UTC).date()

    store = None
    if not args.dry_run or service_key:
        try:
            store = (store_factory or (lambda u, k: SupabaseMarineHeatStore(url=u, service_key=k)))(
                env.get("SUPABASE_URL", ""), service_key
            )
        except MarineHeatStoreError as exc:
            if not args.dry_run:
                log(f"erro_config: {exc}")
                return EXIT_CONFIG
            log(f"dry_run sem leitura do banco: {exc}")
            store = None

    fetcher = fetcher or MarineHeatFetcher()
    status = EXIT_OK
    counts: dict[str, int] = {}

    def write(table: str, rows: list[dict]) -> None:
        counts[table] = counts.get(table, 0) + len(rows)
        if not args.dry_run and rows:
            store.upsert(table, rows)  # type: ignore[union-attr]

    # ---------------------------------------------------------- 1) estacoes virtuais
    def part_vs() -> None:
        nonlocal status
        stations, daily, annual = [], [], []
        for key, station in STATIONS.items():
            try:
                last_db = store.vs_last_date(key) if store is not None else None  # type: ignore[union-attr]
                f = fetcher.fetch(vs_url(station))
                built, _ = build_vs(f, key, last_db, today)
            except DATA_ERRORS as exc:
                log(f"erro_dados estacao {key} {type(exc).__name__}: {exc}")
                status = EXIT_DATA
                continue
            log(f"fonte VS {key} sha256={f.sha256[:12]} last_modified={f.last_modified or '-'}")
            stations += built.stations
            daily += built.daily
            annual += built.annual
            for line in built.info:
                log(f"info {line}")
            for w in built.warnings:
                log(f"aviso {w}")
        write(STATIONS_TABLE, stations)
        write(VS_DAILY_TABLE, daily)
        write(VS_ANNUAL_TABLE, annual)

    # ---------------------------------------------------------- 2) ondas de calor (OISST)
    def part_mhw() -> None:
        existing = {b: (store.mhw_existing(b) if store is not None else {}) for b in BOXES}  # type: ignore[union-attr]
        starts = {b: (store.mhw_event_starts(b) if store is not None else set()) for b in BOXES}  # type: ignore[union-attr]
        years = years_to_fetch(existing, today)
        fetched = {}
        for year in years:
            try:
                f = fetcher.fetch(oisst_url(year))
            except MarineHeatFetchError:
                if year == today.year and today.timetuple().tm_yday <= 3:
                    log(f"info OISST {year}: arquivo do ano ainda nao publicado")
                    continue
                raise
            fetched[year] = (f, oisst_box_means(f.body, year))
        log(f"fonte OISST anos={years[0]}-{years[-1]} ({len(fetched)} arquivos)")
        built = build_mhw(merge_series(existing, fetched), existing, starts)
        for line in built.info:
            log(f"info {line}")
        write(MHW_DAILY_TABLE, built.daily)
        write(MHW_EVENTS_TABLE, built.events)
        for box, stale in built.stale_events.items():
            log(f"info mhw {box}: eventos absorvidos/removidos {','.join(stale)}")
            counts["eventos_removidos"] = counts.get("eventos_removidos", 0) + len(stale)
            if not args.dry_run:
                store.delete_events(box, stale)  # type: ignore[union-attr]

    # ---------------------------------------------------------- 3) estatistica global do BAA (so dias novos)
    def part_global() -> None:
        mask = load_mask(fetcher, log)
        latest, latest_file = latest_published(fetcher, BAA_PRODUCT, today)
        last_db = store.global_last_date() if store is not None else None  # type: ignore[union-attr]
        start = max(latest - timedelta(days=args.global_max_days - 1), BAA_FIRST_DATE)
        if last_db is not None:
            if last_db >= latest:
                log(f"info global: nada novo (ultimo gravado {last_db})")
                return
            if last_db + timedelta(days=1) < start:
                log(f"aviso global: lacuna {last_db + timedelta(days=1)}->{start - timedelta(days=1)}; rodar o backfill")
            start = max(start, last_db + timedelta(days=1))
        rows = []
        day = start
        while day <= latest:
            f = latest_file if day == latest else fetcher.fetch(crw_daily_url(BAA_PRODUCT, day))
            row = global_row(parse_baa_counts(f.body, mask, day), f)
            rows.append(row)
            log(f"info global {day} validos={row['n_valid']} alerta1+={pct_alert(row):.2f}%")
            day += timedelta(days=1)
        years = sorted({int(r["obs_date"][:4]) for r in rows})
        merged: dict[str, dict] = {}
        for y in years:
            if store is not None:
                for r in store.global_rows(date(y, 1, 1), date(y, 12, 31)):  # type: ignore[union-attr]
                    merged[str(r["obs_date"])[:10]] = r
        for r in rows:
            merged[r["obs_date"]] = r
        write(GLOBAL_DAILY_TABLE, rows)
        write(GLOBAL_ANNUAL_TABLE, global_annual(list(merged.values())))

    # ---------------------------------------------------------- 4) mapa regional de DHW
    def part_map() -> None:
        day, f = latest_published(fetcher, DHW_PRODUCT, today)
        cells = parse_dhw_map(f.body, day)
        log(f"fonte DHW {day} sha256={f.sha256[:12]} celulas={len(cells)} dhw_max={max(c.dhw_max for c in cells):.2f}")
        write(MAP_TABLE, map_rows(cells, day, f))

    runners = {"vs": part_vs, "mhw": part_mhw, "global": part_global, "map": part_map}
    for name in args.parts:
        try:
            runners[name]()
        except DATA_ERRORS as exc:
            log(f"erro_dados parte {name} {type(exc).__name__}: {exc}")
            status = EXIT_DATA
    summary = " ".join(f"{k}={v}" for k, v in counts.items())
    if args.dry_run:
        log(f"dry_run registros {summary} (nada gravado)")
    else:
        log(f"upsert_ok {summary}")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
