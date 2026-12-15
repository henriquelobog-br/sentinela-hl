"""CLI Fase Acidificacao: pH/pCO2 da agua do mar (HOT ALOHA publicado, BATS derivado) + CO2 de Mauna Loa -> Supabase.

Exemplos:
  python -m sentinela.cli.climate_acidification_monthly --dry-run
  python -m sentinela.cli.climate_acidification_monthly
  python -m sentinela.cli.climate_acidification_monthly --accept-rebase   # so em disparo manual, apos revisao humana

Ambiente (somente server-side / GitHub Actions; nunca impressos): SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY.
--dry-run nunca grava; se a chave existir, apenas LE as series gravadas para testar as travas.
Cada fonte e independente: falha/trava numa fonte nao grava aquela fonte e a execucao sai com 1. O canario do
HOT (PyCO2SYS x pH/pCO2 publicados) protege as DUAS estacoes: se falhar, nem HOT nem BATS sao gravados.
Series historicas (atraso de 1-2 anos nas estacoes): nada e interpolado nem extrapolado.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, timezone
from typing import Any, Callable, Optional

from sentinela.climate_acidification.carbonate import CarbonateError
from sentinela.climate_acidification.fetch import AcidFetcher, AcidFetchError
from sentinela.climate_acidification.parse import AcidContractError, parse_bats_api
from sentinela.climate_acidification.pipeline import (
    build_bats,
    build_hot,
    build_mlo,
    check_bats_info,
    freshness,
    guard,
    hot_canary,
    ph_trend_per_year,
    TREND_SANITY,
)
from sentinela.climate_acidification.sources import (
    BATS_API_URL,
    BATS_KEY,
    HOT_KEY,
    HOT_URL,
    MLO_KEY,
    MLO_URL,
    bats_data_url,
    bats_info_url,
)
from sentinela.climate_acidification.store import AcidStoreError, SupabaseAcidStore

EXIT_OK, EXIT_DATA, EXIT_CONFIG = 0, 1, 2
DATA_ERRORS = (AcidFetchError, AcidContractError, CarbonateError)


def _redact(text: str, *secrets: str) -> str:
    out = str(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, "[REDACTED]")
    return out


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Acidificacao oceanica mensal (HOT + BATS + Mauna Loa)")
    p.add_argument("--dry-run", action="store_true", help="valida e calcula sem gravar no Supabase")
    p.add_argument("--accept-rebase", action="store_true",
                   help="aceita mudanca do historico antigo (reprocessamento/nova versao); so em disparo manual")
    return p


def _summary(series: str, rows: list[dict[str, Any]]) -> str:
    if series == MLO_KEY:
        rows = sorted(rows, key=lambda r: r["obs_month"])
        last = rows[-1]
        return (f"serie {series} n={len(rows)} {rows[0]['obs_month'][:7]}->{last['obs_month'][:7]} ultimo={last['co2_ppm']:.2f} ppm "
                f"interpolados={sum(r['interpolated'] for r in rows)}")
    rows = sorted(rows, key=lambda r: r["sample_date"])
    last = rows[-1]
    return (f"serie {series} n={len(rows)} {rows[0]['sample_date']}->{last['sample_date']} ultimo pH={last['ph_total_insitu']:.4f} "
            f"pCO2={last['pco2_insitu_uatm']:.1f} uatm Omega_ar={last['omega_aragonite'] if last['omega_aragonite'] is not None else '-'}")


def main(
    argv: Optional[list[str]] = None,
    *,
    env: Optional[dict[str, str]] = None,
    fetcher: Optional[object] = None,
    store_factory: Optional[Callable[[str, str], object]] = None,
    today: Optional[date] = None,
    out=None,
) -> int:
    env = dict(os.environ) if env is None else env
    out = out or sys.stdout
    service_key = env.get("SUPABASE_SERVICE_ROLE_KEY", "")

    def log(message: str) -> None:
        print(_redact(message, service_key), file=out, flush=True)

    args = _parser().parse_args(argv)
    today = today or datetime.now(timezone.utc).date()

    store = None
    if not args.dry_run or service_key:
        try:
            store = (store_factory or (lambda u, k: SupabaseAcidStore(url=u, service_key=k)))(env.get("SUPABASE_URL", ""), service_key)
        except AcidStoreError as exc:
            if not args.dry_run:
                log(f"erro_config: {exc}")
                return EXIT_CONFIG
            log(f"dry_run sem leitura do banco: {exc}")
            store = None

    fetcher = fetcher or AcidFetcher()
    status = EXIT_OK
    by_series: dict[str, list[dict[str, Any]]] = {}

    # 1) HOT (produto publicado) + canario do metodo.
    canary_ok = False
    try:
        hot_f = fetcher.fetch(HOT_URL)
        hot = build_hot(hot_f)
        errors, info = hot_canary(hot)
        log(f"fonte HOT cruzeiros={len(hot)} sha256={hot_f.sha256[:12]} last_modified={hot_f.last_modified or '-'} ({hot[0]['source_version']})")
        log(f"info {info}")
        if errors:
            for err in errors:
                log(f"bloqueado {err}")
            log("nao_gravado: canario do HOT falhou; HOT e BATS nao serao gravados")
            status = EXIT_DATA
        else:
            canary_ok = True
            by_series[HOT_KEY] = hot
    except DATA_ERRORS as exc:
        log(f"erro_dados HOT {type(exc).__name__}: {exc}")
        log("nao_gravado: HOT indisponivel; sem canario o BATS tambem nao sera gravado")
        status = EXIT_DATA

    # 2) BATS (BCO-DMO 3782, versao vigente pela API; DOI conferido no ERDDAP versionado).
    if canary_ok:
        try:
            ver = parse_bats_api(fetcher.fetch(BATS_API_URL).text)
            coverage_end = check_bats_info(fetcher.fetch(bats_info_url(ver.version)).text, ver.version)
            bats_f = fetcher.fetch(bats_data_url(ver.version))
            bats, info = build_bats(bats_f, version=ver.version, issued=ver.issued)
            log(f"fonte BATS versao={ver.version} ({ver.issued}) cobertura_ate={coverage_end} sha256={bats_f.sha256[:12]}")
            log(f"info {info}")
            by_series[BATS_KEY] = bats
        except DATA_ERRORS as exc:
            log(f"erro_dados BATS {type(exc).__name__}: {exc}")
            status = EXIT_DATA

    # 3) Mauna Loa (independente das estacoes).
    try:
        mlo_f = fetcher.fetch(MLO_URL)
        by_series[MLO_KEY] = build_mlo(mlo_f)
        log(f"fonte MLO meses={len(by_series[MLO_KEY])} sha256={mlo_f.sha256[:12]} last_modified={mlo_f.last_modified or '-'}")
    except DATA_ERRORS as exc:
        log(f"erro_dados MLO {type(exc).__name__}: {exc}")
        status = EXIT_DATA

    if not by_series:
        log("nao_gravado: nenhuma fonte valida")
        return EXIT_DATA
    records = [r for rows in by_series.values() for r in rows]
    for series, rows in by_series.items():
        log(_summary(series, rows))
    for station in (HOT_KEY, BATS_KEY):
        slope = ph_trend_per_year(records, station)
        if slope is None:
            continue
        log(f"info tendencia OLS pH in situ {station}: {slope:+.5f}/ano")
        if not TREND_SANITY[0] <= slope <= TREND_SANITY[1]:
            log(f"aviso tendencia {station} {slope:+.5f}/ano fora de {TREND_SANITY} (publicado ~ -0,0017)")
    for warning in freshness(records, today):
        log(f"aviso {warning}")

    # 4) Travas contra o banco.
    try:
        existing = store.existing() if store is not None else {}  # type: ignore[union-attr]
    except AcidStoreError as exc:
        log(f"erro_dados {exc}")
        return EXIT_DATA
    reports = guard(records, existing, accept_rebase=args.accept_rebase)
    blocked = set()
    for series, rep in sorted(reports.items()):
        for err in rep.errors:
            log(f"bloqueado {err}")
        if rep.errors:
            blocked.add(series)
    if blocked:
        status = EXIT_DATA
    series_rows = [r for s in (HOT_KEY, BATS_KEY) if s in by_series and s not in blocked for r in by_series[s]]
    mlo_rows = by_series.get(MLO_KEY, []) if MLO_KEY not in blocked else []
    new_rows = sum(rep.new_rows for s, rep in reports.items() if s not in blocked)
    revised = sum(rep.revised_recent for s, rep in reports.items() if s not in blocked)
    log(f"travas novas={new_rows} revisadas_recentes={revised} bloqueadas={','.join(sorted(blocked)) or '-'}")

    if args.dry_run:
        log(f"dry_run registros_estacoes={len(series_rows)} registros_mlo={len(mlo_rows)} (nada gravado)")
        return status
    try:
        n1 = store.upsert_series(series_rows) if series_rows else 0  # type: ignore[union-attr]
        n2 = store.upsert_mlo(mlo_rows) if mlo_rows else 0  # type: ignore[union-attr]
    except AcidStoreError as exc:
        log(f"erro_dados upsert {exc}")
        return EXIT_DATA
    log(f"upsert_ok estacoes={n1} mlo={n2}")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
