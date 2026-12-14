"""CLI Fase ENSO: RONI/ONI (NOAA CPC) + PSL Nino 3.4 e CPC OISST Nino 3.4 -> Supabase (climate_enso_seasonal).

Exemplos:
  python -m sentinela.cli.climate_enso_monthly --dry-run
  python -m sentinela.cli.climate_enso_monthly
  python -m sentinela.cli.climate_enso_monthly --accept-rebase   # so em disparo manual, apos revisao humana

Ambiente (somente server-side / GitHub Actions; nunca impressos): SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY.
--dry-run nunca grava; se a chave existir, apenas LE a serie gravada para testar as travas.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, timezone
from typing import Callable, Optional

from sentinela.climate_enso.fetch import EnsoFetcher, EnsoFetchError
from sentinela.climate_enso.parse import EnsoContractError
from sentinela.climate_enso.pipeline import SeriesResult, crosscheck, guard, parse_source, records
from sentinela.climate_enso.sources import SOURCES
from sentinela.climate_enso.store import EnsoStoreError, SupabaseEnsoStore

EXIT_OK, EXIT_DATA, EXIT_CONFIG = 0, 1, 2


def _redact(text: str, *secrets: str) -> str:
    out = str(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, "[REDACTED]")
    return out


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="ENSO mensal (RONI/ONI + verificacao cruzada)")
    p.add_argument("--dry-run", action="store_true", help="valida e calcula sem gravar no Supabase")
    p.add_argument(
        "--accept-rebase",
        action="store_true",
        help="aceita mudanca do historico antigo (troca de base/versao); so em disparo manual",
    )
    return p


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
            store = (store_factory or (lambda u, k: SupabaseEnsoStore(url=u, service_key=k)))(
                env.get("SUPABASE_URL", ""), service_key
            )
        except EnsoStoreError as exc:
            if not args.dry_run:
                log(f"erro_config: {exc}")
                return EXIT_CONFIG
            log(f"dry_run sem leitura do banco: {exc}")
            store = None

    fetcher = fetcher or EnsoFetcher()
    results: dict[str, SeriesResult] = {}
    status = EXIT_OK
    for source in SOURCES:
        try:
            fetched = fetcher.fetch(source.url)
            result = parse_source(source, fetched, today=today)
            results[source.series_key] = result
            last = result.values[-1]
            log(
                f"fonte {source.series_key} estacoes={len(result.values)} ultima={last.season_code} {last.year} "
                f"valor={last.anomaly:+.2f} sha256={fetched.sha256[:12]} last_modified={fetched.last_modified or '-'}"
            )
        except (EnsoFetchError, EnsoContractError) as exc:
            log(f"erro_dados {source.series_key} {type(exc).__name__}: {exc}")
            status = EXIT_DATA

    # Fonte primaria obrigatoria: sem RONI/ONI validos nada e gravado.
    if "RONI" not in results or "ONI" not in results:
        log("nao_gravado: RONI e ONI sao obrigatorios")
        return EXIT_DATA

    for warning in crosscheck(results):
        log(f"aviso {warning}")

    to_write: list[dict] = []
    blocked_primary = False
    for key, result in results.items():
        try:
            existing = store.existing(key) if store is not None else {}
        except EnsoStoreError as exc:
            log(f"erro_dados {key} {exc}")
            return EXIT_DATA
        rep = guard(result, existing, accept_rebase=args.accept_rebase)
        for err in rep.errors:
            log(f"bloqueado {err}")
        if rep.errors:
            status = EXIT_DATA
            blocked_primary = blocked_primary or key in ("RONI", "ONI")
            continue
        log(f"serie {key} novas={rep.new_rows} revisadas_recentes={rep.revised_recent}")
        to_write.extend(records(result))

    if blocked_primary:
        log("nao_gravado: trava acionada em serie primaria (RONI/ONI); nada gravado")
        return EXIT_DATA

    if args.dry_run:
        log(f"dry_run registros={len(to_write)} (nada gravado)")
        return status
    try:
        n = store.upsert(to_write)  # type: ignore[union-attr]
    except EnsoStoreError as exc:
        log(f"erro_dados upsert {exc}")
        return EXIT_DATA
    log(f"upsert_ok registros={n}")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
