"""Contrato de seguranca da migracao 060 (Pesca por area) e da consulta de verificacao."""

from __future__ import annotations

import re
from pathlib import Path

from sentinela.climate_fisheries import pipeline as pl
from sentinela.climate_fisheries.sources import AREA_CODES

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "supabase/migrations/060_climate_fisheries_areas.sql"
VERIFY = ROOT / "docs/pesca/060_verificacao.sql"
TABLE = "climate_fisheries_capture_area_annual"
FN = "public.climate_fisheries_area_on_update()"


def _sql(path: Path) -> str:
    lines = (ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.strip().startswith("--"))
    return re.sub(r"\s+", " ", "\n".join(lines).lower())


def test_060_follows_059():
    names = sorted(p.name for p in (ROOT / "supabase/migrations").glob("[0-9][0-9][0-9]_*.sql"))
    assert names.index(MIGRATION.name) == names.index("059_climate_fisheries.sql") + 1
    assert len([n for n in names if n.startswith("060_")]) == 1


def test_060_is_pasteable_short_lines():
    raw = MIGRATION.read_text(encoding="utf-8")
    assert max(len(line) for line in raw.splitlines()) <= 80
    assert not raw.lstrip().startswith("+") and "\n+" not in raw
    sql = _sql(MIGRATION).strip()
    assert sql.startswith("begin;") and sql.endswith("commit;")


def test_060_one_table_no_views_no_policies_no_sequence():
    sql = _sql(MIGRATION)
    assert re.findall(r"create table if not exists public\.(\w+)", sql) == [TABLE]
    for forbidden in ("create view", "create materialized view", "create policy", "disable row level",
                      "security definer", "grant all", " to anon", " to authenticated", " to public",
                      "drop table", "truncate", "delete from", "create sequence", "identity",
                      "globalfishingwatch", "seaaroundus"):
        assert forbidden not in sql, forbidden


def test_060_rls_revoke_then_minimal_grant():
    sql = _sql(MIGRATION)
    assert f"alter table public.{TABLE} enable row level security;" in sql
    revoke = f"revoke all on public.{TABLE} from public, anon, authenticated, service_role;"
    assert revoke in sql
    assert sql.index(revoke) < sql.index(f"on public.{TABLE} to service_role;")
    grants = re.findall(r"grant ([a-z, ]+) on public\.(\w+) to (\w+);", sql)
    assert grants == [("select, insert, update", TABLE, "service_role")]
    assert len(re.findall(r"\bgrant\b", sql)) == 1


def test_060_trigger_function_closed_and_reuses_revisions():
    sql = _sql(MIGRATION)
    assert f"revoke all on function {FN} from public, anon, authenticated, service_role;" in sql
    bodies = re.findall(r"create or replace function (.*?)\$\$;", sql, flags=re.S)
    assert len(bodies) == 1
    assert "security invoker" in bodies[0] and "set search_path = ''" in bodies[0]
    assert "insert into public.climate_fisheries_capture_revisions" in bodies[0]
    assert "'area_' || old.fao_area" in bodies[0]
    assert sql.count("create trigger") == 1
    assert f"before update on public.{TABLE}" in sql


def test_060_columns_match_pipeline_and_areas_pinned():
    raw = MIGRATION.read_text(encoding="utf-8").lower()
    body = raw[raw.index(f"create table if not exists public.{TABLE}"):]
    body = body[: body.index("constraint ")]
    declared = set(re.findall(r"^\s+(\w+)\s+(?:text|integer|double precision|timestamptz)", body, flags=re.M))
    assert set(pl.AREA_COLUMNS) <= declared and declared - set(pl.AREA_COLUMNS) == {"ingested_at", "updated_at"}
    sql = _sql(MIGRATION)
    m = re.search(r"fao_area in \(([^)]*)\)", sql)
    assert m and tuple(re.findall(r"'(\d\d)'", m.group(1))) == AREA_CODES
    assert "source_license = 'cc-by-4.0'" in sql
    assert "'https://www.fao.org/fishery/static/data/capture_' || source_release || '.zip'" in sql
    assert "source_sha256 ~ '^[0-9a-f]{64}$'" in sql


def test_060_verification_is_one_short_read_only_query():
    raw = VERIFY.read_text(encoding="utf-8")
    sql = _sql(VERIFY).strip()
    assert sql.count(";") == 1 and sql.endswith(";")
    assert len(raw.splitlines()) <= 60
    assert max(len(line) for line in raw.splitlines()) <= 70
    assert sql.count("union all") == 7
    for check in ("'tabelas'", "'rls_ligado'", "'policies'", "'grants_anon_auth'", "'service_role'",
                  "'funcao_sem_execute'", "'sequencia_fechada'", "'trigger_area'"):
        assert check in sql
    assert not raw.lstrip().startswith("+") and "\n+" not in raw
    for word in ("delete", "drop", "alter", "create", "grant", "revoke", "truncate", "insert into", "update public"):
        assert not re.search(rf"\b{word}\b", sql), word
