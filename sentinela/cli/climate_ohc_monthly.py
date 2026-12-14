"""CLI Fase OHC: conteudo de calor do oceano (NOAA NCEI, 4 bacias x 0-700/0-2000 m) + JMA (Mundo) -> Supabase.

Exemplos:
  python -m sentinela.cli.climate_ohc_monthly --dry-run
  python -m sentinela.cli.climate_ohc_monthly
  python -m sentinela.cli.climate_ohc_monthly --accept-rebase   # so em disparo manual, apos revisao humana

Ambiente (somente server-side / GitHub Actions; nunca impressos): SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY.
--dry-run nunca grava; se a chave existir, apenas LE a serie gravada para testar as travas.
Valores gravados sao NATIVOS (NCEI: base 1955-2006; JMA: desvio de 1955); a re-referencia a 1991-2020 e feita
no servidor do site.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Optional

from sentinela.climate_ohc.fetch import OhcFetcher, OhcFetchError
from sentinela.climate_ohc.parse import OhcContractError
from sentinela.climate_ohc.pipeline import build_jma, build_ncei, crosscheck, freshness, guard
from sentinela.climate_ohc.sources import JMA_KEY, JMA_URL, NCEI_KEY, all_urls
from sentinela.climate_ohc.store import OhcStoreError, SupabaseOhcStore

EXIT_OK, EXIT_DATA, EXIT_CONFIG = 0, 1, 2


def _redact(text: str, *secrets: str) -> str:
    out = str(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, "[REDACTED]")
    return out


def _parse_http_date(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    try:
        return parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="OHC mensal (NOAA NCEI + verificacao cruzada JMA)")
    p.add_argument("--dry-run", action="store_true", help="valida e calcula sem gravar no Supabase")
    p.add_argument(
        "--accept-rebase",
        action="store_true",
        help="aceita mudanca do historico antigo (reprocessamento/troca de base); so em disparo manual",
    )
    return p


def _summary(records: list[dict]) -> list[str]:
    lines = []
    groups: dict[tuple, list[dict]] = {}
    for r in records:
        groups.setdefault((r["source_key"], r["basin"], r["layer"], r["period_type"]), []).append(r)
    for (src, basin, layer, ptype), rows in sorted(groups.items()):
        rows.sort(key=lambda r: r["period_start"])
        last = rows[-1]
        se = last["stderr_1e22j"] if last["stderr_1e22j"] is not None else last["ci95_1e22j"]
        se_txt = f" se={se:.3f}" if last["stderr_1e22j"] is not None else (f" ic95={se:.2f}" if se is not None else "")
        lines.append(
            f"serie {src}/{basin}/{layer}/{ptype} n={len(rows)} {rows[0]['period_label']}->{last['period_label']} "
            f"ultimo={last['value_1e22j']:.3f}{se_txt}"
        )
    return lines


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
            store = (store_factory or (lambda u, k: SupabaseOhcStore(url=u, service_key=k)))(
                env.get("SUPABASE_URL", ""), service_key
            )
        except OhcStoreError as exc:
            if not args.dry_run:
                log(f"erro_config: {exc}")
                return EXIT_CONFIG
            log(f"dry_run sem leitura do banco: {exc}")
            store = None

    fetcher = fetcher or OhcFetcher()
    status = EXIT_OK

    # 1) NOAA NCEI (primario, obrigatorio): qualquer falha => nada gravado.
    files = {}
    try:
        for url in all_urls():
            if url != JMA_URL:
                files[url] = fetcher.fetch(url)
        built = build_ncei(files)
    except (OhcFetchError, OhcContractError) as exc:
        log(f"erro_dados NCEI {type(exc).__name__}: {exc}")
        log("nao_gravado: NOAA NCEI e obrigatorio")
        return EXIT_DATA
    stamps = [s for s in (_parse_http_date(f.last_modified) for f in files.values()) if s is not None]
    log(f"fonte NCEI arquivos={len(files)} last_modified_max={max(stamps).isoformat() if stamps else '-'}")
    for line in built.info:
        log(f"info {line}")
    for warning in built.warnings:
        log(f"aviso {warning}")
    if built.rebase_errors and not args.accept_rebase:
        for err in built.rebase_errors:
            log(f"bloqueado {err}")
        log("nao_gravado: trava acionada no NOAA NCEI; nada gravado")
        return EXIT_DATA
    records = list(built.records)

    # 2) JMA (verificacao cruzada): falha nao impede gravar o NCEI, mas a execucao sai com erro.
    try:
        jma = fetcher.fetch(JMA_URL)
        jma_records = build_jma(jma)
        log(f"fonte JMA anos={len(jma_records) // 2} sha256={jma.sha256[:12]} last_modified={jma.last_modified or '-'}")
        records.extend(jma_records)
    except (OhcFetchError, OhcContractError) as exc:
        log(f"erro_dados JMA {type(exc).__name__}: {exc}")
        status = EXIT_DATA

    for line in _summary(records):
        log(line)
    info, warnings = crosscheck(records)
    for line in info:
        log(f"info {line}")
    for warning in warnings:
        log(f"aviso {warning}")
    stale = freshness(records, today)
    if stale:
        log(f"aviso {stale}")

    # 3) Travas contra o banco.
    try:
        existing = store.existing() if store is not None else {}
    except OhcStoreError as exc:
        log(f"erro_dados {exc}")
        return EXIT_DATA
    reports = guard(records, existing, accept_rebase=args.accept_rebase)
    blocked: set[tuple] = set()
    for series, rep in sorted(reports.items()):
        for err in rep.errors:
            log(f"bloqueado {err}")
        if rep.errors:
            blocked.add(series)
    if any(s[0] == NCEI_KEY for s in blocked):
        log("nao_gravado: trava acionada no NOAA NCEI; nada gravado")
        return EXIT_DATA
    if blocked:
        status = EXIT_DATA
    to_write = [r for r in records if (r["source_key"], r["basin"], r["layer"], r["period_type"]) not in blocked]
    new_rows = sum(rep.new_rows for s, rep in reports.items() if s not in blocked)
    revised = sum(rep.revised_recent for s, rep in reports.items() if s not in blocked)
    log(f"travas ok novas={new_rows} revisadas_recentes={revised} jma={'bloqueada' if any(s[0] == JMA_KEY for s in blocked) else 'ok'}")

    if args.dry_run:
        log(f"dry_run registros={len(to_write)} (nada gravado)")
        return status
    try:
        n = store.upsert(to_write)  # type: ignore[union-attr]
    except OhcStoreError as exc:
        log(f"erro_dados upsert {exc}")
        return EXIT_DATA
    log(f"upsert_ok registros={n}")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
