"""Backfill do historico global do BAA (desde 1985-03-25), um dia por vez: baixa -> conta -> descarta.

Exemplos:
  python -m sentinela.cli.climate_marine_heat_backfill --year-start 1985 --year-end 1990 --dry-run --max-days 5
  python -m sentinela.cli.climate_marine_heat_backfill --year-start 2024 --year-end 2024

- Retomavel e idempotente: le os dias ja gravados de cada ano e pula; grava a cada --flush-every dias.
- Nunca guarda arquivo em disco (o netCDF e lido da memoria); so os numeros vao para o Supabase.
- Para antes de --deadline-minutes (limite de 6 h do runner) e sai com 0; a proxima execucao continua de onde parou.
Ambiente (somente server-side): SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from sentinela.cli.climate_marine_heat_daily import DATA_ERRORS, _redact, load_mask
from sentinela.climate_marine_heat.fetch import MarineHeatFetcher, NotPublished
from sentinela.climate_marine_heat.parse import parse_baa_counts
from sentinela.climate_marine_heat.pipeline import global_annual, global_row
from sentinela.climate_marine_heat.sources import (
    BAA_FIRST_DATE,
    BAA_PRODUCT,
    crw_daily_url,
)
from sentinela.climate_marine_heat.store import (
    GLOBAL_ANNUAL_TABLE,
    GLOBAL_DAILY_TABLE,
    MarineHeatStoreError,
    SupabaseMarineHeatStore,
)

EXIT_OK, EXIT_DATA, EXIT_CONFIG = 0, 1, 2


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Backfill da estatistica global do BAA (CRW 5 km)")
    p.add_argument("--year-start", type=int, required=True)
    p.add_argument("--year-end", type=int, required=True)
    p.add_argument("--dry-run", action="store_true", help="calcula sem gravar")
    p.add_argument("--max-days", type=int, default=0, help="limite de dias processados (0 = sem limite)")
    p.add_argument("--flush-every", type=int, default=31, help="grava a cada N dias calculados")
    p.add_argument("--deadline-minutes", type=float, default=330.0, help="para antes deste tempo")
    return p


def main(
    argv: list[str] | None = None,
    *,
    env: dict[str, str] | None = None,
    fetcher: object | None = None,
    store_factory: Callable[[str, str], object] | None = None,
    today: date | None = None,
    clock: Callable[[], float] = time.monotonic,
    out=None,
) -> int:
    env = dict(os.environ) if env is None else env
    out = out or sys.stdout
    service_key = env.get("SUPABASE_SERVICE_ROLE_KEY", "")

    def log(message: str) -> None:
        print(_redact(message, service_key), file=out, flush=True)

    args = _parser().parse_args(argv)
    today = today or datetime.now(UTC).date()
    if not (BAA_FIRST_DATE.year <= args.year_start <= args.year_end <= today.year):
        log(f"erro_config: anos devem estar entre {BAA_FIRST_DATE.year} e {today.year} (inicio <= fim)")
        return EXIT_CONFIG
    if args.max_days < 0 or not 1 <= args.flush_every <= 366 or args.deadline_minutes <= 0:
        log("erro_config: --max-days >= 0, --flush-every 1-366, --deadline-minutes > 0")
        return EXIT_CONFIG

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
    started = clock()
    deadline = started + args.deadline_minutes * 60
    total_days = total_bytes = total_written = 0
    missing: list[str] = []
    try:
        mask = load_mask(fetcher, log)
        for year in range(args.year_start, args.year_end + 1):
            first = max(date(year, 1, 1), BAA_FIRST_DATE)
            last = min(date(year, 12, 31), today - timedelta(days=1))
            existing = {str(r["obs_date"])[:10]: r for r in (store.global_rows(first, last) if store else [])}  # type: ignore[union-attr]
            new_rows: list[dict] = []
            buffer: list[dict] = []
            y_started, y_bytes, skipped = clock(), 0, 0
            day = first
            stop = False
            while day <= last:
                if day.isoformat() in existing:
                    skipped += 1
                    day += timedelta(days=1)
                    continue
                if (args.max_days and total_days >= args.max_days) or clock() >= deadline:
                    stop = True
                    break
                try:
                    f = fetcher.fetch(crw_daily_url(BAA_PRODUCT, day))
                except NotPublished:
                    missing.append(day.isoformat())
                    day += timedelta(days=1)
                    continue
                row = global_row(parse_baa_counts(f.body, mask, day), f)
                y_bytes += len(f.body)
                del f  # descarta o arquivo do dia
                new_rows.append(row)
                buffer.append(row)
                total_days += 1
                if len(buffer) >= args.flush_every:
                    if not args.dry_run:
                        total_written += store.upsert(GLOBAL_DAILY_TABLE, buffer)  # type: ignore[union-attr]
                    buffer = []
                day += timedelta(days=1)
            if buffer and not args.dry_run:
                total_written += store.upsert(GLOBAL_DAILY_TABLE, buffer)  # type: ignore[union-attr]
            merged = dict(existing)
            for r in new_rows:
                merged[r["obs_date"]] = r
            annual = global_annual(list(merged.values())) if merged else []
            if annual and not args.dry_run:
                store.upsert(GLOBAL_ANNUAL_TABLE, annual)  # type: ignore[union-attr]
            secs = clock() - y_started
            total_bytes += y_bytes
            per_day = f" media={y_bytes / len(new_rows) / 1e6:.2f} MB e {secs / len(new_rows):.2f} s por dia" if new_rows else ""
            log(f"ano {year} novos={len(new_rows)} ja_gravados={skipped} bytes={y_bytes}{per_day}")
            if stop:
                log("parada: limite de dias ou de tempo atingido; a proxima execucao continua deste ponto")
                break
    except DATA_ERRORS as exc:
        log(f"erro_dados {type(exc).__name__}: {exc}")
        log(f"parcial: dias_calculados={total_days} gravados={total_written} (o que foi gravado fica; rodar de novo)")
        return EXIT_DATA
    if missing:
        log(f"aviso dias sem arquivo publicado ({len(missing)}): {','.join(missing[:10])}{'...' if len(missing) > 10 else ''}")
    mode = "dry_run (nada gravado)" if args.dry_run else f"gravados={total_written}"
    log(f"fim dias_calculados={total_days} bytes={total_bytes} segundos={clock() - started:.1f} {mode}")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
