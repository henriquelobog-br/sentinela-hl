"""CLI Fase 3B: agregados mensais MERRA-2 nativo -> Supabase (climate_merra2_monthly).

Exemplos:
  python -m sentinela.cli.climate_merra2_monthly --discover-only
  python -m sentinela.cli.climate_merra2_monthly --dry-run
  python -m sentinela.cli.climate_merra2_monthly --year-month 2026-10
  python -m sentinela.cli.climate_merra2_monthly --year-month 1991-01 --through-year-month 1991-12

Ambiente (somente server-side / GitHub Actions; nunca impressos):
  SENTINELA_EARTHDATA_TOKEN, SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from sentinela.climate_reanalysis.catalog import REGIONS, VARIABLES
from sentinela.climate_reanalysis.cmr import CmrClient, CmrError, discover, validate_year_month
from sentinela.climate_reanalysis.earthdata import (
    EarthdataAuthError,
    EarthdataDownloader,
    EarthdataError,
    redact,
)
from sentinela.climate_reanalysis.netcdf_reader import Merra2ContractError
from sentinela.climate_reanalysis.pipeline import attach_baselines, process_month
from sentinela.climate_reanalysis.store import ClimateStoreError, SupabaseClimateStore

MAX_RANGE_MONTHS = 36
# Modo agendado: mes anterior + o anterior a ele (catch-up de publicacao atrasada ou falha anterior).
SCHEDULED_LOOKBACK_MONTHS = 2
EXPECTED_ROWS_PER_MONTH = len(REGIONS) * len(VARIABLES)
EXIT_OK, EXIT_DATA, EXIT_CONFIG, EXIT_AUTH = 0, 1, 2, 3


def _months(start: str, end: str) -> list[str]:
    y, m = (int(p) for p in start.split("-"))
    ey, em = (int(p) for p in end.split("-"))
    out = []
    while (y, m) <= (ey, em):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _previous_months(today: date, count: int) -> list[str]:
    """Os `count` meses anteriores ao mes de `today`, em ordem cronologica."""
    y, m = today.year, today.month
    out = []
    for _ in range(count):
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        out.append(f"{y:04d}-{m:02d}")
    return list(reversed(out))


def _not_published_yet(month: Optional[str], exc: Exception) -> bool:
    """Mes pedido explicitamente e ausente no CMR, ou granulo listado mas ainda indisponivel (HTTP 404)."""
    if month is None:
        return False
    if isinstance(exc, CmrError):
        return str(exc).endswith(f"ainda sem granulo publicado para {month}")
    return type(exc) is EarthdataError and str(exc).startswith("HTTP 404 ")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="MERRA-2 nativo mensal (Fase 3B de Clima)")
    p.add_argument("--year-month", help="YYYY-MM (padrao: ultimo mes comum publicado nas 3 colecoes)")
    p.add_argument("--through-year-month", help="YYYY-MM final para carga em lote (inclusive)")
    p.add_argument("--dry-run", action="store_true", help="calcula sem gravar no Supabase")
    p.add_argument("--discover-only", action="store_true", help="so consulta o CMR (sem token)")
    p.add_argument("--work-dir", type=Path, default=None)
    p.add_argument(
        "--scheduled",
        action="store_true",
        help="modo agendado: processa os 2 meses anteriores; mes ainda nao publicado termina com sucesso sem gravar",
    )
    return p


def main(
    argv: Optional[list[str]] = None,
    *,
    env: Optional[dict[str, str]] = None,
    cmr: Optional[CmrClient] = None,
    downloader_factory: Optional[Callable[[str], object]] = None,
    store_factory: Optional[Callable[[str, str], object]] = None,
    today: Optional[date] = None,
    out=None,
) -> int:
    env = dict(os.environ) if env is None else env
    out = out or sys.stdout
    token = env.get("SENTINELA_EARTHDATA_TOKEN", "")
    service_key = env.get("SUPABASE_SERVICE_ROLE_KEY", "")

    def log(message: str) -> None:
        print(redact(message, token, service_key), file=out, flush=True)

    args = _parser().parse_args(argv)
    try:
        months: list[Optional[str]]
        if args.year_month:
            validate_year_month(args.year_month)
            if args.through_year_month:
                validate_year_month(args.through_year_month)
                months = list(_months(args.year_month, args.through_year_month))
                if not months or len(months) > MAX_RANGE_MONTHS:
                    raise ValueError(f"intervalo deve ter de 1 a {MAX_RANGE_MONTHS} meses")
            else:
                months = [args.year_month]
        elif args.through_year_month:
            raise ValueError("--through-year-month exige --year-month")
        elif args.scheduled:
            months = []  # definido depois, com a data de hoje
        else:
            months = [None]
        if args.scheduled and (args.year_month or args.through_year_month):
            raise ValueError("--scheduled nao aceita --year-month/--through-year-month")
    except ValueError as exc:
        log(f"erro_config: {exc}")
        return EXIT_CONFIG

    cmr = cmr or CmrClient()
    today = today or datetime.now(timezone.utc).date()
    if args.scheduled and not months:
        months = list(_previous_months(today, SCHEDULED_LOOKBACK_MONTHS))
        log(f"agendado meses_alvo={','.join(m for m in months if m)}")

    store = None
    if not args.dry_run and not args.discover_only:
        try:
            store = (store_factory or (lambda u, k: SupabaseClimateStore(url=u, service_key=k)))(
                env.get("SUPABASE_URL", ""), service_key
            )
        except ClimateStoreError as exc:
            log(f"erro_config: {exc}")
            return EXIT_CONFIG

    downloader = None
    if not args.discover_only:
        if not token.strip():
            log("erro_auth: SENTINELA_EARTHDATA_TOKEN ausente (configure o secret no GitHub Actions)")
            return EXIT_AUTH
        downloader = (downloader_factory or (lambda t: EarthdataDownloader(t)))(token)

    status = EXIT_OK
    for month in months:
        try:
            granules = discover(cmr, month, today=today)
            ym = next(iter(granules.values())).year_month
            log("discover " + json.dumps({k: g.granule_name for k, g in granules.items()}, sort_keys=True))
            if args.discover_only:
                continue
            result = process_month(ym, granules, downloader, work_dir=args.work_dir, log=log)
            if store is not None:
                attach_baselines(result, store)
            for row in result.rows:
                log(
                    "row "
                    + json.dumps(
                        {
                            "year_month": row.year_month,
                            "region": row.region_key,
                            "variable": row.variable,
                            "value": round(row.value, 6),
                            "unit": row.unit,
                            "anomaly": None if row.anomaly is None else round(row.anomaly, 6),
                            "cells": f"{row.valid_cells}/{row.total_cells}",
                        },
                        sort_keys=True,
                    )
                )
            for note in result.warnings:
                log(f"aviso {ym} {note}")
            for reason in result.rejected:
                log(f"rejeitado {reason}")
                status = EXIT_DATA
            if result.rejected or len(result.rows) != EXPECTED_ROWS_PER_MONTH:
                log(
                    f"nao_gravado year_month={ym} rows={len(result.rows)}/{EXPECTED_ROWS_PER_MONTH} "
                    "regioes/variaveis rejeitadas; mes incompleto nunca e gravado"
                )
                status = EXIT_DATA
            elif store is not None:
                n = store.upsert([r.record() for r in result.rows])
                log(f"upsert_ok year_month={ym} rows={n}")
            else:
                log(f"dry_run year_month={ym} rows={len(result.rows)} (nada gravado)")
        except EarthdataAuthError as exc:
            log(f"erro_auth: {exc}")
            return EXIT_AUTH
        except (CmrError, EarthdataError) as exc:
            if args.scheduled and _not_published_yet(month, exc):
                log(f"agendado_nao_publicado year_month={month}: ainda nao publicado; nada gravado ({exc})")
                continue
            log(f"erro_dados {type(exc).__name__}: {exc}")
            status = EXIT_DATA
        except (CmrError, EarthdataError, Merra2ContractError, ClimateStoreError, ValueError) as exc:
            log(f"erro_dados {type(exc).__name__}: {exc}")
            status = EXIT_DATA
        except Exception as exc:  # fail-closed sem traceback (evita qualquer eco de ambiente)
            log(f"erro_inesperado {type(exc).__name__}: {exc}")
            status = EXIT_DATA
    return status


if __name__ == "__main__":
    raise SystemExit(main())
