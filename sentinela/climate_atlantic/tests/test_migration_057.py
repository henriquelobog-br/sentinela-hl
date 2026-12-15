"""Contrato de seguranca da migracao 057 (Atlantico) e da consulta de verificacao."""

from __future__ import annotations

import re
from pathlib import Path

from sentinela.climate_atlantic import pipeline as pl

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "supabase/migrations/057_climate_atlantic.sql"
VERIFY = ROOT / "docs/clima-atlantico/057_verificacao.sql"
TABLES = ("climate_amoc_monthly", "climate_atlantic_sst_monthly", "climate_atlantic_revisions")
EXPECTED = {
    "climate_amoc_monthly": "select, insert, update",
    "climate_atlantic_sst_monthly": "select, insert, update",
    "climate_atlantic_revisions": "insert",
}
SEQ = "public.climate_atlantic_revisions_id_seq"
FNS = ("public.climate_amoc_monthly_on_update()", "public.climate_atlantic_sst_monthly_on_update()")


def _sql(path: Path) -> str:
    return "\n".join(ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.strip().startswith("--")).lower()


def test_057_follows_056():
    names = sorted(p.name for p in (ROOT / "supabase/migrations").glob("[0-9][0-9][0-9]_*.sql"))
    assert names.index(MIGRATION.name) == names.index("056_climate_acidification.sql") + 1
    assert len([n for n in names if n.startswith("057_")]) == 1


def test_057_creates_exactly_three_tables_no_views_no_policies():
    sql = _sql(MIGRATION)
    assert set(re.findall(r"create table if not exists public\.(\w+)", sql)) == set(TABLES)
    for forbidden in ("create view", "create materialized view", "create policy", "disable row level", "security definer",
                      "grant all", " to anon", " to authenticated", " to public", "drop table", "truncate", "delete from"):
        assert forbidden not in sql, forbidden
    assert sql.strip().startswith("begin;") and sql.strip().endswith("commit;")


def test_057_rls_on_every_table():
    sql = _sql(MIGRATION)
    for t in TABLES:
        assert f"alter table public.{t} enable row level security;" in sql


def test_057_revokes_everyone_including_service_role_before_minimal_grants():
    sql = _sql(MIGRATION)
    for t in TABLES:
        revoke = f"revoke all on public.{t} from public, anon, authenticated, service_role;"
        assert revoke in sql
        assert sql.index(revoke) < sql.index(f" on public.{t} to service_role;")
    grants = re.findall(r"grant ([a-z, ]+) on public\.(\w+) to (\w+);", sql)
    assert {g[1]: g[0] for g in grants} == EXPECTED and len(grants) == 3
    assert {g[2] for g in grants} == {"service_role"}
    assert sum(len(g[0].split(",")) for g in grants) == 7
    assert not any("delete" in g[0] or "truncate" in g[0] for g in grants)
    assert len(re.findall(r"\bgrant\b", sql)) == 3  # nenhum outro grant (sequencia/funcao/schema)


def test_057_sequence_and_trigger_functions_closed():
    sql = _sql(MIGRATION)
    assert f"revoke all on sequence {SEQ} from public, anon, authenticated, service_role;" in sql
    for fn in FNS:
        assert f"revoke all on function {fn} from public, anon, authenticated, service_role;" in sql
    bodies = re.findall(r"create or replace function (.*?)\$\$;", sql, flags=re.S)
    assert len(bodies) == 2
    for body in bodies:
        assert "security invoker" in body and "set search_path = ''" in body
        assert "insert into public.climate_atlantic_revisions" in body
    assert "generated always as identity" in sql
    assert sql.count("create trigger") == 2
    assert "before update on public.climate_amoc_monthly" in sql and "before update on public.climate_atlantic_sst_monthly" in sql


def test_057_columns_match_pipeline_records():
    sql = _sql(MIGRATION)
    for table, cols in (("climate_amoc_monthly", pl.AMOC_COLUMNS), ("climate_atlantic_sst_monthly", pl.SST_COLUMNS)):
        body = sql[sql.index(f"create table if not exists public.{table}"):]
        body = body[: body.index("constraint ")]
        declared = re.findall(r"^\s+(\w+)\s+(?:text|integer|date|double precision|boolean|timestamptz|bigint)", body, flags=re.M)
        assert set(cols) <= set(declared), set(cols) - set(declared)
        assert set(declared) - set(cols) <= {"ingested_at", "updated_at"}


def test_057_provenance_constraints_pin_sources():
    sql = _sql(MIGRATION)
    assert "series_key = 'rapid_26n'" in sql
    assert "https://rapid.ac.uk/sites/default/files/rapid_data/data/rapid_transports_" in sql
    assert "https://psl.noaa.gov/data/correlation/tna.data" in sql and "https://psl.noaa.gov/data/correlation/tsa.data" in sql
    assert "base_period = '1991-2020'" in sql and "sst_product = 'hadisst1.1'" in sql
    assert "(index_key = 'psl_tna' and source_url = 'https://psl.noaa.gov/data/correlation/tna.data')" in sql
    assert "(index_key = 'psl_tsa' and source_url = 'https://psl.noaa.gov/data/correlation/tsa.data')" in sql


def test_057_verification_is_one_short_read_only_query():
    raw = VERIFY.read_text(encoding="utf-8")
    sql = _sql(VERIFY).strip()
    assert sql.count(";") == 1 and sql.endswith(";")
    # Linhas curtas: colar no SQL Editor nao pode cortar no meio da linha (ocorreu em 14/12).
    assert len(raw.splitlines()) <= 60
    assert max(len(line) for line in raw.splitlines()) <= 72
    assert sql.count("union all") == 7  # 8 checagens
    for check in ("'tabelas'", "'rls_ligado'", "'policies'", "'grants_anon_auth'", "'service_role'",
                  "'funcoes_sem_execute'", "'sequencia_fechada'", "'triggers'"):
        assert check in sql
    assert "checagem" in sql and "resultado" in sql and "esperado" in sql and " ok" in sql
    for part in ("'climate_amoc_monthly:insert,select,update'", "' climate_atlantic_revisions:insert'",
                 "' climate_atlantic_sst_monthly:insert,select,update'"):
        assert sql.count(part) == 1, part
    assert not raw.lstrip().startswith("+") and "\n+" not in raw
    for word in ("insert", "update", "delete", "drop", "alter", "create", "grant", "revoke", "truncate"):
        assert not re.search(rf"^\s*{word}\b", sql, flags=re.M), word
    for word in ("delete", "drop", "alter", "create", "grant", "revoke", "truncate"):
        assert not re.search(rf"\b{word}\b", sql), word
