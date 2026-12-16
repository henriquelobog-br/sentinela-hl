"""CLI Fase Pesca global: captura marinha anual da FAO (por oceano e por area), top 10 paises e estoques -> Supabase.

Exemplos:
  python -m sentinela.cli.climate_fisheries_annual --dry-run
  python -m sentinela.cli.climate_fisheries_annual
  python -m sentinela.cli.climate_fisheries_annual --offline         # nao consulta a FAO ao vivo
  python -m sentinela.cli.climate_fisheries_annual --accept-rebase   # so em disparo manual, apos revisao

Ambiente (somente server-side / GitHub Actions; nunca impressos): SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY.
--dry-run nunca grava; se a chave existir, apenas LE o que esta gravado para testar a trava.

Fonte: agregado versionado da edicao fixada (sentinela/climate_fisheries/data/fao_capture_<edicao>/,
conferido por sha256). A FAO ao vivo (indice de https://www.fao.org/fishery/static/Data/) e consultada:
- edicao mais nova que a fixada -> baixa o zip, agrega e usa (aviso: atualizar a copia por PR);
- mesma edicao e mesmo sha256 -> "fao_ao_vivo: igual" (o agregado ao vivo e comparado com o versionado);
- mesma edicao e sha256 diferente -> aviso e segue com o versionado;
- HTTP 403/rede/fora do contrato -> "fao_ao_vivo: indisponivel (...)" e segue com o versionado.
Estoques: sentinela/climate_fisheries/data/fao_stock_status.csv (transcricao revisada por PR da SOFIA).
Tudo ou nada: falha de contrato ou trava -> nada e gravado e a execucao sai com 1.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from sentinela.climate_fisheries.fetch import FaoFetcher, FisheriesFetchError
from sentinela.climate_fisheries.parse import (
    Aggregate,
    FisheriesContractError,
    aggregate_zip,
    parse_release_index,
    parse_stock_csv,
)
from sentinela.climate_fisheries.pipeline import (
    AREA_KEY,
    build_annual,
    build_area,
    build_stock,
    build_top,
    freshness,
    guard,
)
from sentinela.climate_fisheries.sources import (
    AREA_CODES,
    FAO_INDEX_URL,
    OCEAN_AREAS,
    WORLD,
    release_key,
    release_url,
)
from sentinela.climate_fisheries.store import (
    ANNUAL_TABLE,
    AREA_TABLE,
    STOCK_TABLE,
    TOP_TABLE,
    FisheriesStoreError,
    SupabaseFisheriesStore,
)
from sentinela.climate_fisheries.vendored import load_vendored

EXIT_OK, EXIT_DATA, EXIT_CONFIG = 0, 1, 2
DATA_ERRORS = (FisheriesFetchError, FisheriesContractError, ValueError)
STOCK_CSV = Path(__file__).resolve().parents[1] / "climate_fisheries" / "data" / "fao_stock_status.csv"


def _redact(text: str, *secrets: str) -> str:
    out = str(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, "[REDACTED]")
    return out


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Pesca global: captura marinha anual da FAO por oceano")
    p.add_argument("--dry-run", action="store_true", help="valida sem gravar no Supabase")
    p.add_argument("--accept-rebase", action="store_true",
                   help="aceita revisao grande de valores ja gravados (edicao nova da FAO); so em disparo manual")
    p.add_argument("--offline", action="store_true", help="nao consulta a FAO ao vivo (usa so o agregado versionado)")
    return p


def _why(exc: Exception) -> str:
    msg = str(exc)
    m = re.search(r"HTTP (\d{3})", msg)
    if m:
        return f"HTTP {m.group(1)}"
    if "falha de rede" in msg:
        return "falha de rede"
    return "resposta fora do contrato"


def choose_source(fetcher: Any, vendored: Any, log: Callable[[str], None]) -> tuple[Aggregate, str, str]:
    """Devolve (agregado, edicao, sha256 do zip). Nunca levanta: qualquer falha ao vivo usa o versionado."""
    fallback = (vendored.aggregate, vendored.release, vendored.zip_sha256)
    try:
        releases = parse_release_index(fetcher.fetch(FAO_INDEX_URL).body)
        latest = releases[-1]
        if release_key(latest) < release_key(vendored.release):
            log(f"fao_ao_vivo: indice sem a edicao {vendored.release} (ultima {latest}); usando a copia versionada")
            return fallback
        live = fetcher.fetch(release_url(latest))
        if latest == vendored.release and live.sha256 != vendored.zip_sha256:
            log(f"fao_ao_vivo: diferente sha256={live.sha256[:12]} versionado={vendored.zip_sha256[:12]} "
                f"(mesma edicao {latest}; aviso: revisar por PR; seguindo com a copia versionada)")
            return fallback
        agg = aggregate_zip(live.body)
    except DATA_ERRORS as exc:
        log(f"fao_ao_vivo: indisponivel ({_why(exc)}); seguindo com a copia versionada")
        return fallback
    except Exception as exc:  # a consulta ao vivo nunca derruba a execucao
        log(f"fao_ao_vivo: indisponivel ({type(exc).__name__}); seguindo com a copia versionada")
        return fallback
    if latest == vendored.release:
        if agg == vendored.aggregate:
            log(f"fao_ao_vivo: igual edicao={latest} sha256={live.sha256[:12]}")
        else:
            log("fao_ao_vivo: mesmo zip mas agregado diferente do versionado (aviso: revisar por PR); "
                "seguindo com a copia versionada")
        return fallback
    log(f"fao_ao_vivo: edicao nova {latest} sha256={live.sha256[:12]} anos={agg.first_year}-{agg.last_year}; "
        f"usando a FAO ao vivo (aviso: atualizar a copia versionada por PR)")
    return agg, latest, live.sha256


def _mt(t: float) -> str:
    return f"{t / 1e6:.2f} Mt"


def _summary(annual: list[dict[str, Any]], top: list[dict[str, Any]], stock: list[dict[str, Any]],
             log: Callable[[str], None], area: Optional[list[dict[str, Any]]] = None) -> None:
    world = [r for r in annual if r["series_key"] == WORLD]
    peak = max(world, key=lambda r: r["catch_t"])
    last = world[-1]
    log(f"serie {WORLD} n={len(world)} {world[0]['obs_year']}->{last['obs_year']} primeiro={_mt(world[0]['catch_t'])} "
        f"pico={peak['obs_year']}:{_mt(peak['catch_t'])} ultimo={_mt(last['catch_t'])} "
        f"imputado_ultimo={last['imputed_t'] / last['catch_t']:.1%}")
    for key in OCEAN_AREAS:
        rows = [r for r in annual if r["series_key"] == key]
        p = max(rows, key=lambda r: r["catch_t"])
        log(f"serie {key} n={len(rows)} {rows[0]['obs_year']}->{rows[-1]['obs_year']} "
            f"pico={p['obs_year']}:{_mt(p['catch_t'])} ultimo={_mt(rows[-1]['catch_t'])}")
    area = area or []
    codes = [a for a in AREA_CODES if any(r["fao_area"] == a for r in area)]
    log(f"areas n={len(codes)} linhas={len(area)} soma_areas=WORLD (tolerancia 1 t)")
    for code in codes:
        rows = [r for r in area if r["fao_area"] == code]
        log(f"area {code} n={len(rows)} {rows[0]['obs_year']}->{rows[-1]['obs_year']} "
            f"ultimo={_mt(rows[-1]['catch_t'])}")
    log("top " + "; ".join(f"{r['rank']}.{r['country_iso3'] or r['country_un']} {_mt(r['catch_t'])} "
                           f"({r['catch_t'] / r['world_marine_t']:.1%})" for r in top))
    log("estoques " + "; ".join(f"{r['obs_year']}/{r['method']}={r['sustainable_pct']:g}%" for r in stock))


def main(
    argv: Optional[list[str]] = None,
    *,
    env: Optional[dict[str, str]] = None,
    fetcher: Optional[object] = None,
    store_factory: Optional[Callable[[str, str], object]] = None,
    stock_csv: Optional[Path] = None,
    vendored_dir: Optional[Path] = None,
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
            factory = store_factory or (lambda u, k: SupabaseFisheriesStore(url=u, service_key=k))
            store = factory(env.get("SUPABASE_URL", ""), service_key)
        except FisheriesStoreError as exc:
            if not args.dry_run:
                log(f"erro_config: {exc}")
                return EXIT_CONFIG
            log(f"dry_run sem leitura do banco: {exc}")
            store = None

    try:
        vendored = load_vendored(vendored_dir)
        log(f"fonte FAO_VERSIONADO edicao={vendored.release} zip_sha256={vendored.zip_sha256[:12]} "
            f"anos={vendored.aggregate.first_year}-{vendored.aggregate.last_year}")
        if args.offline:
            log("fao_ao_vivo: desligado (--offline); usando a copia versionada")
            agg, release, sha = vendored.aggregate, vendored.release, vendored.zip_sha256
        else:
            agg, release, sha = choose_source(fetcher or FaoFetcher(), vendored, log)
        raw_stock = (stock_csv or STOCK_CSV).read_bytes()
        stock_sha = hashlib.sha256(raw_stock).hexdigest()
        stock_rows = parse_stock_csv(raw_stock.decode("utf-8"))
        log(f"fonte SOFIA_CSV sha256={stock_sha[:12]} pontos={len(stock_rows)}")
        annual = build_annual(agg, release, sha)
        area = build_area(agg, annual, release, sha)
        top = build_top(agg, annual, release, sha)
        stock = build_stock(stock_rows, stock_sha)
    except DATA_ERRORS as exc:
        log(f"erro_dados {exc}")
        return EXIT_DATA
    except OSError as exc:
        log(f"erro_dados arquivo de dados ilegivel ({type(exc).__name__})")
        return EXIT_DATA

    log(f"edicao_usada={release} fonte={release_url(release)} licenca=CC-BY-4.0")
    _summary(annual, top, stock, log, area)
    for warning in freshness(agg, today):
        log(f"aviso {warning}")

    try:
        existing = store.existing_annual() if store is not None else {}  # type: ignore[union-attr]
        existing_area = store.existing_area() if store is not None else {}  # type: ignore[union-attr]
    except FisheriesStoreError as exc:
        log(f"erro_dados {exc}")
        return EXIT_DATA
    rep = guard(annual, existing, accept_rebase=args.accept_rebase)
    rep_area = guard(area, existing_area, accept_rebase=args.accept_rebase, key=AREA_KEY)
    for err in rep.errors:
        log(f"bloqueado {err}")
    for err in rep_area.errors:
        log(f"bloqueado areas: {err}")
    log(f"trava novos={rep.new_rows} revisados={rep.revised} grandes={rep.large} max_rel={rep.max_rel:.2%} "
        f"bloqueada={'sim' if rep.errors else 'nao'}")
    log(f"trava_areas novos={rep_area.new_rows} revisados={rep_area.revised} grandes={rep_area.large} "
        f"max_rel={rep_area.max_rel:.2%} bloqueada={'sim' if rep_area.errors else 'nao'}")
    if rep.errors or rep_area.errors:
        return EXIT_DATA
    if args.dry_run:
        log(f"dry_run anual={len(annual)} areas={len(area)} top={len(top)} estoques={len(stock)} (nada gravado)")
        return EXIT_OK
    try:
        n_annual = store.upsert(ANNUAL_TABLE, annual)  # type: ignore[union-attr]
        n_area = store.upsert(AREA_TABLE, area)  # type: ignore[union-attr]
        n_top = store.upsert(TOP_TABLE, top)  # type: ignore[union-attr]
        n_stock = store.upsert(STOCK_TABLE, stock)  # type: ignore[union-attr]
    except FisheriesStoreError as exc:
        log(f"erro_dados upsert {exc}")
        return EXIT_DATA
    log(f"upsert_ok anual={n_annual} areas={n_area} top={n_top} estoques={n_stock}")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
