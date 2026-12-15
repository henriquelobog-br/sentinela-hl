"""Contrato de seguranca da migracao 059 (Pesca global) e da consulta de verificacao."""

from __future__ import annotations

import re
from pathlib import Path

from sentinela.climate_fisheries import pipeline as pl

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "supabase/migrations/059_climate_fisheries.sql"
VERIFY = ROOT / "docs/pesca/059_verificacao.sql"
TABLES = ("climate_fisheries_capture_annual", "climate_fisheries_top_countries",
          "climate_fisheries_stock_status", "climate_fisheries_capture_revisions")
EXPECTED = {
    "climate_fisheries_capture_annual": "select, insert, update",
    "climate_fisheries_top_countries": "select, insert, update",
    "climate_fisheries_stock_status": "select, insert, update",
    "climate_fisheries_capture_revisions": "insert",
}
SEQ = "public.climate_fisheries_capture_revisions_id_seq"
FN = "public.climate_fisheries_capture_on_update()"


def _sql(path: Path) -> str:
    lines = (ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.strip().startswith("--"))
    return re.sub(r"\s+", " ", "\n".join(lines).lower())


def test_059_follows_058():
    names = sorted(p.name for p in (ROOT / "supabase/migrations").glob("[0-9][0-9][0-9]_*.sql"))
    assert names.index(MIGRATION.name) == names.index("058_climate_hypoxia.sql") + 1
    assert len([n for n in names if n.startswith("059_")]) == 1


def test_059_is_pasteable_short_lines():
    raw = MIGRATION.read_text(encoding="utf-8")
    assert max(len(line) for line in raw.splitlines()) <= 85
    assert not raw.lstrip().startswith("+") and "\n+" not in raw
    sql = _sql(MIGRATION).strip()
    assert sql.startswith("begin;") and sql.endswith("commit;")


def test_059_creates_four_tables_no_views_no_policies():
    sql = _sql(MIGRATION)
    assert set(re.findall(r"create table if not exists public\.(\w+)", sql)) == set(TABLES)
    for forbidden in ("create view", "create materialized view", "create policy", "disable row level",
                      "security definer", "grant all", " to anon", " to authenticated", " to public",
                      "drop table", "truncate", "delete from", "seaaroundus", "sea around us", "owid"):
        assert forbidden not in sql, forbidden


def test_059_rls_on_every_table():
    sql = _sql(MIGRATION)
    for t in TABLES:
        assert f"alter table public.{t} enable row level security;" in sql


def test_059_revokes_everyone_before_minimal_grants():
    sql = _sql(MIGRATION)
    for t in TABLES:
        revoke = f"revoke all on public.{t} from public, anon, authenticated, service_role;"
        assert revoke in sql
        assert sql.index(revoke) < sql.index(f" on public.{t} to service_role;")
    grants = re.findall(r"grant ([a-z, ]+) on public\.(\w+) to (\w+);", sql)
    assert {g[1]: g[0] for g in grants} == EXPECTED and len(grants) == 4
    assert {g[2] for g in grants} == {"service_role"}
    assert sum(len(g[0].split(",")) for g in grants) == 10
    assert len(re.findall(r"\bgrant\b", sql)) == 4


def test_059_sequence_and_trigger_function_closed():
    sql = _sql(MIGRATION)
    assert f"revoke all on sequence {SEQ} from public, anon, authenticated, service_role;" in sql
    assert f"revoke all on function {FN} from public, anon, authenticated, service_role;" in sql
    bodies = re.findall(r"create or replace function (.*?)\$\$;", sql, flags=re.S)
    assert len(bodies) == 1
    assert "security invoker" in bodies[0] and "set search_path = ''" in bodies[0]
    assert "insert into public.climate_fisheries_capture_revisions" in bodies[0]
    assert sql.count("create trigger") == 1
    assert "before update on public.climate_fisheries_capture_annual" in sql


def _declared(table: str) -> set[str]:
    raw = MIGRATION.read_text(encoding="utf-8").lower()
    body = raw[raw.index(f"create table if not exists public.{table}"):]
    body = body[: body.index("constraint ")]
    return set(re.findall(r"^\s+(\w+)\s+(?:text|integer|double precision|timestamptz|bigint)", body, flags=re.M))


def test_059_columns_match_pipeline_records():
    for table, cols in (("climate_fisheries_capture_annual", pl.ANNUAL_COLUMNS),
                        ("climate_fisheries_top_countries", pl.TOP_COLUMNS),
                        ("climate_fisheries_stock_status", pl.STOCK_COLUMNS)):
        declared = _declared(table)
        assert set(cols) <= declared, set(cols) - declared
        assert declared - set(cols) <= {"ingested_at", "updated_at"}


def test_059_provenance_pins_fao_license_and_url():
    sql = _sql(MIGRATION)
    assert sql.count("source_license = 'cc-by-4.0'") == 2
    assert sql.count("'https://www.fao.org/fishery/static/data/capture_' || source_release || '.zip'") == 2
    assert "source_sha256 ~ '^[0-9a-f]{64}$'" in sql
    assert "'^https://www\\.fao\\.org/3/[a-z0-9]+/online/'" in sql
    assert "('world', 'atlantic', 'med_black_sea', 'indian', 'pacific', 'southern')" in sql
    assert "method in ('fao_1974_series', 'fao_2026_method')" in sql


def test_059_verification_is_one_short_read_only_query():
    raw = VERIFY.read_text(encoding="utf-8")
    sql = _sql(VERIFY).strip()
    assert sql.count(";") == 1 and sql.endswith(";")
    assert len(raw.splitlines()) <= 60
    assert max(len(line) for line in raw.splitlines()) <= 70
    assert sql.count("union all") == 7
    for check in ("'tabelas'", "'rls_ligado'", "'policies'", "'grants_anon_auth'", "'service_role'",
                  "'funcoes_sem_execute'", "'sequencia_fechada'", "'triggers'"):
        assert check in sql
    for t in TABLES:
        assert f"('{t}')" in sql
    assert not raw.lstrip().startswith("+") and "\n+" not in raw
    for word in ("delete", "drop", "alter", "create", "grant", "revoke", "truncate", "insert into", "update public"):
        assert not re.search(rf"\b{word}\b", sql), word
