"""Contrato de seguranca da migracao 058 (Zonas mortas) e da consulta de verificacao."""

from __future__ import annotations

import re
from pathlib import Path

from sentinela.climate_hypoxia import pipeline as pl

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "supabase/migrations/058_climate_hypoxia.sql"
VERIFY = ROOT / "docs/zonas-mortas/058_verificacao.sql"
TABLES = ("climate_hypoxia_annual", "climate_hypoxia_revisions")
EXPECTED = {"climate_hypoxia_annual": "select, insert, update", "climate_hypoxia_revisions": "insert"}
SEQ = "public.climate_hypoxia_revisions_id_seq"
FN = "public.climate_hypoxia_annual_on_update()"


def _sql(path: Path) -> str:
    return "\n".join(ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.strip().startswith("--")).lower()


def test_058_follows_057():
    names = sorted(p.name for p in (ROOT / "supabase/migrations").glob("[0-9][0-9][0-9]_*.sql"))
    assert names.index(MIGRATION.name) == names.index("057_climate_atlantic.sql") + 1
    assert len([n for n in names if n.startswith("058_")]) == 1


def test_058_creates_exactly_two_tables_no_views_no_policies():
    sql = _sql(MIGRATION)
    assert set(re.findall(r"create table if not exists public\.(\w+)", sql)) == set(TABLES)
    for forbidden in ("create view", "create materialized view", "create policy", "disable row level", "security definer",
                      "grant all", " to anon", " to authenticated", " to public", "drop table", "truncate", "delete from",
                      "climate_hypoxia_sites"):
        assert forbidden not in sql, forbidden
    assert sql.strip().startswith("begin;") and sql.strip().endswith("commit;")


def test_058_rls_on_every_table():
    sql = _sql(MIGRATION)
    for t in TABLES:
        assert f"alter table public.{t} enable row level security;" in sql


def test_058_revokes_everyone_including_service_role_before_minimal_grants():
    sql = _sql(MIGRATION)
    for t in TABLES:
        revoke = f"revoke all on public.{t} from public, anon, authenticated, service_role;"
        assert revoke in sql
        assert sql.index(revoke) < sql.index(f" on public.{t} to service_role;")
    grants = re.findall(r"grant ([a-z, ]+) on public\.(\w+) to (\w+);", sql)
    assert {g[1]: g[0] for g in grants} == EXPECTED and len(grants) == 2
    assert {g[2] for g in grants} == {"service_role"}
    assert sum(len(g[0].split(",")) for g in grants) == 4
    assert len(re.findall(r"\bgrant\b", sql)) == 2  # nenhum outro grant (sequencia/funcao/schema)


def test_058_sequence_and_trigger_function_closed():
    sql = _sql(MIGRATION)
    assert f"revoke all on sequence {SEQ} from public, anon, authenticated, service_role;" in sql
    assert f"revoke all on function {FN} from public, anon, authenticated, service_role;" in sql
    bodies = re.findall(r"create or replace function (.*?)\$\$;", sql, flags=re.S)
    assert len(bodies) == 1
    assert "security invoker" in bodies[0] and "set search_path = ''" in bodies[0]
    assert "insert into public.climate_hypoxia_revisions" in bodies[0]
    assert sql.count("create trigger") == 1 and "before update on public.climate_hypoxia_annual" in sql


def test_058_columns_match_pipeline_records():
    sql = _sql(MIGRATION)
    body = sql[sql.index("create table if not exists public.climate_hypoxia_annual"):]
    body = body[: body.index("constraint ")]
    declared = re.findall(r"^\s+(\w+)\s+(?:text|integer|date|double precision|boolean|timestamptz|bigint)", body, flags=re.M)
    assert set(pl.ANNUAL_COLUMNS) <= set(declared), set(pl.ANNUAL_COLUMNS) - set(declared)
    assert set(declared) - set(pl.ANNUAL_COLUMNS) <= {"ingested_at", "updated_at"}


def test_058_provenance_pins_licensed_sources_only():
    sql = _sql(MIGRATION)
    assert "system_key = 'gulf_latex_shelf'" in sql
    assert "source_kind = 'griidc_cc0'" in sql and "source_license = 'cc0-1.0'" in sql
    assert "source_doi = '10.7266/n7gf0rkz'" in sql and "'https://data.griidc.org/data/r4.x264.000:0032'" in sql
    assert "source_kind = 'noaa_release'" in sql and "source_license = 'us-gov-pd'" in sql
    assert "2.589988110336" in sql
    for dropped in ("smhi", "vims", "chesapeake", "baltic"):
        assert dropped not in sql, dropped


def test_058_verification_is_one_short_read_only_query():
    raw = VERIFY.read_text(encoding="utf-8")
    sql = _sql(VERIFY).strip()
    assert sql.count(";") == 1 and sql.endswith(";")
    assert len(raw.splitlines()) <= 60
    assert max(len(line) for line in raw.splitlines()) <= 72
    assert sql.count("union all") == 7  # 8 checagens
    for check in ("'tabelas'", "'rls_ligado'", "'policies'", "'grants_anon_auth'", "'service_role'",
                  "'funcoes_sem_execute'", "'sequencia_fechada'", "'triggers'"):
        assert check in sql
    assert "checagem" in sql and "resultado" in sql and "esperado" in sql and " ok" in sql
    for part in ("'climate_hypoxia_annual:insert,select,update'", "' climate_hypoxia_revisions:insert'"):
        assert sql.count(part) == 1, part
    assert not raw.lstrip().startswith("+") and "\n+" not in raw
    for word in ("delete", "drop", "alter", "create", "grant", "revoke", "truncate", "insert into", "update public"):
        assert not re.search(rf"\b{word}\b", sql), word
