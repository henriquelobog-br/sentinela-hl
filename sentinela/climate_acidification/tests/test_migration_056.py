"""Contrato de seguranca da migracao 056 (acidificacao) e da consulta de verificacao."""

from __future__ import annotations

import re
from pathlib import Path

from sentinela.climate_acidification import pipeline as pl

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "supabase/migrations/056_climate_acidification.sql"
VERIFY = ROOT / "docs/clima-acidificacao/056_verificacao.sql"
TABLES = ("climate_acidification_series", "climate_acidification_revisions", "climate_atm_co2_monthly")
EXPECTED = {
    "climate_acidification_series": "select, insert, update",
    "climate_acidification_revisions": "insert",
    "climate_atm_co2_monthly": "select, insert, update",
}
SEQ = "public.climate_acidification_revisions_id_seq"
FN = "public.climate_acidification_series_on_update()"


def _sql(path: Path) -> str:
    return "\n".join(ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.strip().startswith("--")).lower()


def test_056_follows_055():
    names = sorted(p.name for p in (ROOT / "supabase/migrations").glob("[0-9][0-9][0-9]_*.sql"))
    assert names.index(MIGRATION.name) == names.index("055_climate_ohc_sea_level_service_role_grants.sql") + 1
    assert len([n for n in names if n.startswith("056_")]) == 1


def test_056_creates_exactly_three_tables_no_views_no_policies():
    sql = _sql(MIGRATION)
    assert set(re.findall(r"create table if not exists public\.(\w+)", sql)) == set(TABLES)
    for forbidden in ("create view", "create materialized view", "create policy", "disable row level", "security definer",
                      "grant all", " to anon", " to authenticated", " to public", "drop table", "truncate", "delete from"):
        assert forbidden not in sql, forbidden
    assert sql.strip().startswith("begin;") and sql.strip().endswith("commit;")


def test_056_rls_on_every_table():
    sql = _sql(MIGRATION)
    for t in TABLES:
        assert f"alter table public.{t} enable row level security;" in sql


def test_056_revokes_everyone_including_service_role_before_minimal_grants():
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


def test_056_sequence_and_trigger_function_closed():
    sql = _sql(MIGRATION)
    assert f"revoke all on sequence {SEQ} from public, anon, authenticated, service_role;" in sql
    assert f"revoke all on function {FN} from public, anon, authenticated, service_role;" in sql
    fn = sql[sql.index("create or replace function"): sql.index("$$;")]
    assert "security invoker" in fn and "set search_path = ''" in fn
    assert "generated always as identity" in sql
    assert sql.count("create trigger") == 1 and "before update on public.climate_acidification_series" in sql


def test_056_columns_match_pipeline_records():
    sql = _sql(MIGRATION)
    for table, cols in (("climate_acidification_series", pl.SERIES_COLUMNS), ("climate_atm_co2_monthly", pl.MLO_COLUMNS)):
        body = sql[sql.index(f"create table if not exists public.{table}"):]
        body = body[: body.index("constraint ")]
        declared = re.findall(r"^\s+(\w+)\s+(?:text|integer|date|double precision|boolean|timestamptz|bigint)", body, flags=re.M)
        assert set(cols) <= set(declared), set(cols) - set(declared)
        assert set(declared) - set(cols) <= {"ingested_at", "updated_at"}


def test_056_provenance_constraints_pin_sources():
    sql = _sql(MIGRATION)
    assert "source_url = 'https://hahana.soest.hawaii.edu/hot/hotco2/hot_surface_co2.txt'" in sql
    assert r"bcodmo_dataset_3782_v[0-9]+\.csv\?" in sql
    assert "source_url = 'https://gml.noaa.gov/webdata/ccgg/trends/co2/co2_mm_mlo.csv'" in sql
    assert "station_key in ('hot_aloha', 'bats')" in sql


def test_056_verification_is_one_short_read_only_query():
    raw = VERIFY.read_text(encoding="utf-8")
    sql = _sql(VERIFY).strip()
    assert sql.count(";") == 1 and sql.endswith(";")
    assert len(raw.splitlines()) <= 16
    assert sql.count("union all") == 7  # 8 checagens
    for check in ("'tabelas'", "'rls_ligado'", "'policies'", "'grants_anon_auth'", "'service_role_por_tabela'",
                  "'funcao_sem_execute'", "'sequencia_fechada'", "'trigger'"):
        assert check in sql
    assert "checagem" in sql and "resultado" in sql and "esperado" in sql and " ok " in sql
    expected = "climate_acidification_revisions:insert climate_acidification_series:insert,select,update climate_atm_co2_monthly:insert,select,update"
    assert sql.count(expected) == 2
    assert not raw.lstrip().startswith("+") and "\n+" not in raw
    for word in ("insert", "update", "delete", "drop", "alter", "create", "grant", "revoke", "truncate"):
        assert not re.search(rf"^\s*{word}\b", sql, flags=re.M), word
    for word in ("delete", "drop", "alter", "create", "grant", "revoke", "truncate"):
        assert not re.search(rf"\b{word}\b", sql), word
