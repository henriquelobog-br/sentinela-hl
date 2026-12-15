"""Contrato da migracao 055: service_role volta ao minimo nas tabelas da 051 (OHC) e da 052 (nivel do mar)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "supabase/migrations/055_climate_ohc_sea_level_service_role_grants.sql"
VERIFY = ROOT / "docs/clima-ohc/055_verificacao.sql"

TABLES_051_052 = (
    "climate_ohc_series",
    "climate_ohc_revisions",
    "climate_sea_level_series",
    "climate_sea_level_vlm",
    "climate_sea_level_regional",
    "climate_sea_level_revisions",
)
EXPECTED = {
    "climate_ohc_series": "select, insert, update",
    "climate_ohc_revisions": "insert",
    "climate_sea_level_series": "select, insert, update",
    "climate_sea_level_vlm": "select, insert, update",
    "climate_sea_level_regional": "select, insert, update",
    "climate_sea_level_revisions": "insert",
}


def _sql(path: Path) -> str:
    return "\n".join(ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.strip().startswith("--")).lower()


def test_055_follows_054():
    names = sorted(p.name for p in (ROOT / "supabase/migrations").glob("[0-9][0-9][0-9]_*.sql"))
    assert names.index(MIGRATION.name) == names.index("054_climate_marine_heat_service_role_grants.sql") + 1


def test_055_covers_every_table_created_in_051_and_052():
    created: set[str] = set()
    for name in ("051_climate_ohc.sql", "052_climate_sea_level.sql"):
        sql = _sql(ROOT / "supabase/migrations" / name)
        created |= set(re.findall(r"create table if not exists public\.(\w+)", sql))
        assert "create view" not in sql and "create materialized view" not in sql
    assert created == set(TABLES_051_052)


def test_055_revokes_all_then_grants_minimum_only_to_service_role():
    sql = _sql(MIGRATION)
    for t in TABLES_051_052:
        assert f"revoke all on public.{t} from service_role;" in sql
        assert sql.index(f"revoke all on public.{t} from service_role;") < sql.index(f" on public.{t} to service_role;")
    grants = re.findall(r"grant ([a-z, ]+) on public\.(\w+) to (\w+);", sql)
    assert len(grants) == 6 and {g[2] for g in grants} == {"service_role"}
    assert {g[1]: g[0] for g in grants} == EXPECTED
    assert sum(len(g[0].split(",")) for g in grants) == 14
    assert not any("delete" in g[0] for g in grants)
    for forbidden in ("create policy", "create table", "create view", "alter table", "drop ", "truncate", "disable row level",
                      " to anon", " to authenticated", " to public", "grant all"):
        assert forbidden not in sql, forbidden
    assert sql.strip().startswith("begin;") and sql.strip().endswith("commit;")


def test_055_matches_store_operations():
    ohc = (ROOT / "sentinela/climate_ohc/store.py").read_text(encoding="utf-8")
    sl = (ROOT / "sentinela/climate_sea_level/store.py").read_text(encoding="utf-8")
    for src in (ohc, sl):
        assert "resolution=merge-duplicates" in src  # upsert = insert + update (+ select)
        assert ".delete(" not in src and ".patch(" not in src
    assert "revisions" not in ohc and "revisions" not in sl  # revisions so pelo trigger


def test_055_verification_is_one_short_read_only_query():
    sql = _sql(VERIFY).strip()
    assert sql.count(";") == 1 and sql.endswith(";")
    assert "union all" in sql and "'14'" in sql
    assert len(sql.splitlines()) <= 32
    for word in ("insert", "update", "delete", "drop", "alter", "create", "grant", "revoke", "truncate"):
        if word in ("insert", "update"):
            # aparecem so como literais de privilegio esperado ('INSERT'/'UPDATE'), nunca como comando
            assert not re.search(rf"^\s*{word}\b", sql, flags=re.M), word
        else:
            assert not re.search(rf"\b{word}\b", sql), word
