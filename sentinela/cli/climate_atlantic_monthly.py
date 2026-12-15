"""CLI Fase Atlantico: AMOC a 26,5N (RAPID-MOCHA-WBTS) + indices TNA/TSA (NOAA PSL, HadISST1.1) -> Supabase.

Exemplos:
  python -m sentinela.cli.climate_atlantic_monthly --dry-run
  python -m sentinela.cli.climate_atlantic_monthly
  python -m sentinela.cli.climate_atlantic_monthly --accept-rebase   # so em disparo manual, apos revisao humana

Ambiente (somente server-side / GitHub Actions; nunca impressos): SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY.
--dry-run nunca grava; se a chave existir, apenas LE o que esta gravado para testar as travas.
Cada fonte e independente: falha/trava numa fonte nao grava aquela fonte e a execucao sai com 1.
Canario do PSL: o rodape do TNA tem de citar HadISST1.1 e 'Climo 1991-2020' e a media 1991-2020 de cada mes tem
de ser ~0 nas duas series; se o TNA falhar, o TSA (mesmo produto) tambem nao e gravado.
RAPID: a versao vigente vem da pagina de download (fallback com aviso); versao nova que mude o historico alem do
limite so e gravada com --accept-rebase. Serie historica (atraso de ~2 anos): nada e interpolado nem extrapolado.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, timezone
from typing import Any, Callable, Optional

from sentinela.climate_atlantic.fetch import AtlanticFetcher, AtlanticFetchError
from sentinela.climate_atlantic.parse import AtlanticContractError, discover_version, parse_psl, parse_rapid, psl_canary
from sentinela.climate_atlantic.pipeline import build_rapid, build_sst, freshness, guard_rapid, guard_sst
from sentinela.climate_atlantic.sources import (
    RAPID_DOWNLOAD_PAGE,
    RAPID_KEY,
    RAPID_KNOWN_VERSION,
    SST_URLS,
    TNA_KEY,
    TSA_KEY,
    rapid_layers_url,
    rapid_transports_url,
    version_sort_key,
)
from sentinela.climate_atlantic.store import AtlanticStoreError, SupabaseAtlanticStore

EXIT_OK, EXIT_DATA, EXIT_CONFIG = 0, 1, 2
DATA_ERRORS = (AtlanticFetchError, AtlanticContractError)


def _redact(text: str, *secrets: str) -> str:
    out = str(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, "[REDACTED]")
    return out


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Atlantico mensal (AMOC RAPID 26,5N + TNA/TSA do PSL)")
    p.add_argument("--dry-run", action="store_true", help="valida sem gravar no Supabase")
    p.add_argument("--accept-rebase", action="store_true",
                   help="aceita mudanca do historico antigo (versao nova do RAPID/troca no PSL); so em disparo manual")
    return p


def _sst_summary(key: str, rows: list[dict[str, Any]]) -> str:
    last = rows[-1]
    return (f"serie {key} n={len(rows)} {rows[0]['obs_month'][:7]}->{last['obs_month'][:7]} ultimo={last['anomaly_c']:+.2f} degC "
            f"provisorios={sum(r['is_provisional'] for r in rows)}")


def _rapid_summary(rows: list[dict[str, Any]]) -> str:
    vals = [r["amoc_sv"] for r in rows]
    mean = sum(vals) / len(vals)
    return (f"serie {RAPID_KEY} versao={rows[0]['source_version']} n={len(rows)} {rows[0]['obs_month'][:7]}->{rows[-1]['obs_month'][:7]} "
            f"media={mean:.2f} Sv min={min(vals):.2f} max={max(vals):.2f} ultimo={vals[-1]:.2f} Sv")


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
            store = (store_factory or (lambda u, k: SupabaseAtlanticStore(url=u, service_key=k)))(env.get("SUPABASE_URL", ""), service_key)
        except AtlanticStoreError as exc:
            if not args.dry_run:
                log(f"erro_config: {exc}")
                return EXIT_CONFIG
            log(f"dry_run sem leitura do banco: {exc}")
            store = None

    fetcher = fetcher or AtlanticFetcher()
    status = EXIT_OK
    sst: dict[str, list[dict[str, Any]]] = {}
    rapid: list[dict[str, Any]] = []

    # 1) PSL TNA (com canario do periodo-base) e TSA (so se o TNA passar no canario).
    tna_ok = False
    for key in (TNA_KEY, TSA_KEY):
        if key == TSA_KEY and not tna_ok:
            log("nao_gravado: PSL_TSA bloqueado porque o canario/leitura do PSL_TNA falhou (mesmo produto)")
            status = EXIT_DATA
            break
        try:
            f = fetcher.fetch(SST_URLS[key])
            series = parse_psl(f.text, key, today)
            errors = psl_canary(series)
            log(f"fonte {key} sha256={f.sha256[:12]} last_modified={f.last_modified or '-'} anos={series.first_year}-{series.last_year}")
            if errors:
                for err in errors:
                    log(f"bloqueado canario {err}")
                status = EXIT_DATA
                continue
            sst[key] = build_sst(series, f)
            tna_ok = tna_ok or key == TNA_KEY
        except DATA_ERRORS as exc:
            log(f"erro_dados {key} {type(exc).__name__}: {exc}")
            status = EXIT_DATA

    # 2) RAPID: versao vigente (pagina de download) -> transports + layers.
    try:
        version = None
        try:
            version = discover_version(fetcher.fetch(RAPID_DOWNLOAD_PAGE).html)
            if version is None:
                log(f"aviso pagina de download sem nomes de arquivo reconheciveis; usando {RAPID_KNOWN_VERSION}")
        except DATA_ERRORS as exc:
            log(f"aviso descoberta da versao do RAPID falhou ({type(exc).__name__}: {exc}); usando {RAPID_KNOWN_VERSION}")
        if version is None:
            version = RAPID_KNOWN_VERSION
        elif version_sort_key(version) < version_sort_key(RAPID_KNOWN_VERSION):
            log(f"aviso pagina de download anuncia {version}, mais antiga que {RAPID_KNOWN_VERSION}; usando {RAPID_KNOWN_VERSION}")
            version = RAPID_KNOWN_VERSION
        t_f = fetcher.fetch(rapid_transports_url(version))
        l_f = fetcher.fetch(rapid_layers_url(version))
        release = parse_rapid(t_f.body, l_f.body, version, today)
        rapid = build_rapid(release, t_f, l_f)
        log(f"fonte {RAPID_KEY} versao={version} doi={release.doi} cobertura_ate={release.coverage_end} "
            f"sha256={t_f.sha256[:12]}/{l_f.sha256[:12]} last_modified={t_f.last_modified or '-'}")
    except DATA_ERRORS as exc:
        log(f"erro_dados {RAPID_KEY} {type(exc).__name__}: {exc}")
        status = EXIT_DATA

    if not sst and not rapid:
        log("nao_gravado: nenhuma fonte valida")
        return EXIT_DATA
    for key, rows in sst.items():
        log(_sst_summary(key, rows))
    if rapid:
        log(_rapid_summary(rapid))
    records = [r for rows in sst.values() for r in rows] + rapid
    for warning in freshness(records, today):
        log(f"aviso {warning}")

    # 3) Travas contra o banco.
    try:
        old_sst = store.existing_sst() if store is not None else {}  # type: ignore[union-attr]
        old_amoc = store.existing_amoc() if store is not None else {}  # type: ignore[union-attr]
    except AtlanticStoreError as exc:
        log(f"erro_dados {exc}")
        return EXIT_DATA
    reports = guard_sst([r for rows in sst.values() for r in rows], old_sst, accept_rebase=args.accept_rebase)
    if rapid:
        reports[RAPID_KEY] = guard_rapid(rapid, old_amoc, accept_rebase=args.accept_rebase)
    blocked = set()
    for key, rep in sorted(reports.items()):
        for err in rep.errors:
            log(f"bloqueado {err}")
        if rep.errors:
            blocked.add(key)
    if blocked:
        status = EXIT_DATA
    sst_rows = [r for k in (TNA_KEY, TSA_KEY) if k in sst and k not in blocked for r in sst[k]]
    amoc_rows = rapid if rapid and RAPID_KEY not in blocked else []
    log("travas " + " ".join(f"{k}:novos={rep.new_rows},revisados={rep.revised},max_delta={rep.max_change:.3f}" for k, rep in sorted(reports.items()))
        + f" bloqueadas={','.join(sorted(blocked)) or '-'}")

    if args.dry_run:
        log(f"dry_run registros_sst={len(sst_rows)} registros_amoc={len(amoc_rows)} (nada gravado)")
        return status
    try:
        n1 = store.upsert_sst(sst_rows) if sst_rows else 0  # type: ignore[union-attr]
        n2 = store.upsert_amoc(amoc_rows) if amoc_rows else 0  # type: ignore[union-attr]
    except AtlanticStoreError as exc:
        log(f"erro_dados upsert {exc}")
        return EXIT_DATA
    log(f"upsert_ok sst={n1} amoc={n2}")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
