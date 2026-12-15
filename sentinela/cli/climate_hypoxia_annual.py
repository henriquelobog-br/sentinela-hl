"""CLI Fase Zonas mortas: area anual da zona hipoxica do Golfo do Mexico (GRIIDC CC0 + comunicados NOAA) -> Supabase.

Exemplos:
  python -m sentinela.cli.climate_hypoxia_annual --dry-run
  python -m sentinela.cli.climate_hypoxia_annual
  python -m sentinela.cli.climate_hypoxia_annual --accept-rebase   # so em disparo manual, apos revisao humana

Ambiente (somente server-side / GitHub Actions; nunca impressos): SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY.
--dry-run nunca grava; se a chave existir, apenas LE o que esta gravado para testar a trava.
Tudo ou nada: se o GRIIDC ou o CSV curado falharem no contrato, nada e gravado e a execucao sai com 1.
1985-2014 vem do arquivo CC0 do GRIIDC (baixado); 2015+ vem de sentinela/climate_hypoxia/data/gulf_noaa_releases.csv
(transcricao revisada por PR dos comunicados NOAA, dominio publico). 1989 e 2016 ficam sem linha.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from sentinela.climate_hypoxia.fetch import HypoxiaFetcher, HypoxiaFetchError
from sentinela.climate_hypoxia.parse import HypoxiaContractError, parse_file_list, parse_griidc_xlsx, parse_noaa_csv
from sentinela.climate_hypoxia.pipeline import build_griidc, build_noaa, freshness, guard, merge
from sentinela.climate_hypoxia.sources import GRIIDC_FILE_LIST_URL, GRIIDC_KNOWN_FILE_ID, SYSTEM_KEY, griidc_download_url
from sentinela.climate_hypoxia.store import HypoxiaStoreError, SupabaseHypoxiaStore

EXIT_OK, EXIT_DATA, EXIT_CONFIG = 0, 1, 2
DATA_ERRORS = (HypoxiaFetchError, HypoxiaContractError, ValueError)
NOAA_CSV = Path(__file__).resolve().parents[1] / "climate_hypoxia" / "data" / "gulf_noaa_releases.csv"


def _redact(text: str, *secrets: str) -> str:
    out = str(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, "[REDACTED]")
    return out


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Zonas mortas: area anual da zona hipoxica do Golfo do Mexico")
    p.add_argument("--dry-run", action="store_true", help="valida sem gravar no Supabase")
    p.add_argument("--accept-rebase", action="store_true",
                   help="aceita mudanca de area ja gravada (arquivo novo do GRIIDC/correcao NOAA); so em disparo manual")
    return p


def _summary(rows: list[dict[str, Any]]) -> str:
    conv = sum(r["km2_converted"] for r in rows)
    last = rows[-1]
    return (f"serie {SYSTEM_KEY} n={len(rows)} {rows[0]['obs_year']}->{last['obs_year']} ultimo={last['area_km2']:.0f} km2 "
            f"convertidos_mi2={conv} griidc={sum(r['source_kind'] == 'GRIIDC_CC0' for r in rows)} "
            f"noaa={sum(r['source_kind'] == 'NOAA_RELEASE' for r in rows)}")


def main(
    argv: Optional[list[str]] = None,
    *,
    env: Optional[dict[str, str]] = None,
    fetcher: Optional[object] = None,
    store_factory: Optional[Callable[[str, str], object]] = None,
    noaa_csv: Optional[Path] = None,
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
            store = (store_factory or (lambda u, k: SupabaseHypoxiaStore(url=u, service_key=k)))(env.get("SUPABASE_URL", ""), service_key)
        except HypoxiaStoreError as exc:
            if not args.dry_run:
                log(f"erro_config: {exc}")
                return EXIT_CONFIG
            log(f"dry_run sem leitura do banco: {exc}")
            store = None

    fetcher = fetcher or HypoxiaFetcher()
    try:
        listing = fetcher.fetch(GRIIDC_FILE_LIST_URL)
        file_id = parse_file_list(listing.body)
        if file_id != GRIIDC_KNOWN_FILE_ID:
            log(f"aviso GRIIDC fileId mudou: {GRIIDC_KNOWN_FILE_ID} -> {file_id} (a trava compara os valores)")
        xlsx = fetcher.fetch(griidc_download_url(file_id))
        griidc_rows = parse_griidc_xlsx(xlsx.body)
        log(f"fonte GRIIDC fileId={file_id} sha256={xlsx.sha256[:12]} anos={griidc_rows[0].year}-{griidc_rows[-1].year} n={len(griidc_rows)}")
        raw_csv = (noaa_csv or NOAA_CSV).read_bytes()
        csv_sha = hashlib.sha256(raw_csv).hexdigest()
        noaa_rows = parse_noaa_csv(raw_csv.decode("utf-8"), today=today)
        log(f"fonte NOAA_CSV sha256={csv_sha[:12]} anos={noaa_rows[0].year}-{noaa_rows[-1].year} n={len(noaa_rows)}")
        records = merge(build_griidc(griidc_rows, xlsx.sha256), build_noaa(noaa_rows, csv_sha))
    except DATA_ERRORS as exc:
        log(f"erro_dados {exc}")
        return EXIT_DATA
    except OSError as exc:
        log(f"erro_dados CSV NOAA ilegivel ({type(exc).__name__})")
        return EXIT_DATA
    log(_summary(records))
    for warning in freshness(records, today):
        log(f"aviso {warning}")

    try:
        existing = store.existing_annual() if store is not None else {}  # type: ignore[union-attr]
    except HypoxiaStoreError as exc:
        log(f"erro_dados {exc}")
        return EXIT_DATA
    rep = guard(records, existing, accept_rebase=args.accept_rebase)
    for err in rep.errors:
        log(f"bloqueado {err}")
    log(f"trava novos={rep.new_rows} revisados={rep.revised} max_delta={rep.max_change:.0f} bloqueada={'sim' if rep.errors else 'nao'}")
    if rep.errors:
        return EXIT_DATA
    if args.dry_run:
        log(f"dry_run registros={len(records)} (nada gravado)")
        return EXIT_OK
    try:
        n = store.upsert_annual(records)  # type: ignore[union-attr]
    except HypoxiaStoreError as exc:
        log(f"erro_dados upsert {exc}")
        return EXIT_DATA
    log(f"upsert_ok anual={n}")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
