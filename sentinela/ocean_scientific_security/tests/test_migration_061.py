"""Contrato da migracao 061 (etapa 1: revoga escrita anon/authenticated nas 4 tabelas ocean_scientific_*)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "supabase/migrations/061_ocean_scientific_revoke_anon_write.sql"
VERIFY = ROOT / "docs/ocean-scientific/061_verificacao.sql"
TABLES = [
    "ocean_scientific_indicators",
    "ocean_scientific_indicator_history",
    "ocean_scientific_indicator_runs",
    "ocean_scientific_indicator_series",
]
WRITE = ["insert", "update", "delete", "truncate", "trigger", "references"]


def _sql(path: Path) -> str:
    lines = (ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.strip().startswith("--"))
    return re.sub(r"\s+", " ", "\n".join(lines).lower()).strip()


def test_061_follows_060_and_is_unique():
    names = sorted(p.name for p in (ROOT / "supabase/migrations").glob("[0-9][0-9][0-9]_*.sql"))
    assert names.index(MIGRATION.name) == names.index("060_climate_fisheries_areas.sql") + 1
    # 061 vem logo depois da 060; migracoes posteriores (062+) sao permitidas.
    assert MIGRATION.name in names
    assert len([n for n in names if n.startswith("061_")]) == 1


def test_061_is_pasteable_short_lines_transactional():
    raw = MIGRATION.read_text(encoding="utf-8")
    assert max(len(line) for line in raw.splitlines()) <= 80
    assert not raw.lstrip().startswith("+") and "\n+" not in raw
    sql = _sql(MIGRATION)
    assert sql.startswith("begin;") and sql.endswith("commit;")
    assert sql.count("begin;") == 1 and sql.count("commit;") == 1


def test_061_single_revoke_exact_scope():
    sql = _sql(MIGRATION)
    revokes = re.findall(r"revoke ([a-z, ]+?) on table ([a-z0-9_., ]+?) from ([a-z, ]+);", sql)
    assert len(revokes) == 1
    privs, tables, roles = revokes[0]
    assert [p.strip() for p in privs.split(",")] == WRITE
    assert [x.strip() for x in tables.split(",")] == ["public." + n for n in TABLES]
    assert [x.strip() for x in roles.split(",")] == ["public", "anon", "authenticated"]
    assert "select" not in privs
    assert len(re.findall(r"\brevoke\b", sql)) == 1


def test_061_touches_nothing_else():
    sql = _sql(MIGRATION)
    assert not re.search(r"\bgrant\b", sql)
    for forbidden in (
        "service_role", "drop policy", "create policy", "alter policy", "alter table",
        "disable row level", "drop table", "delete from", "truncate table", "insert into",
        "update public", "function public", "sequence", "create ", "drop ", "alter ",
        "ocean_global", "security definer",
    ):
        assert forbidden not in sql, forbidden
    mentioned = set(re.findall(r"public\.(ocean_\w+)", sql))
    assert mentioned == set(TABLES)


def test_061_final_check_raises_on_leftovers():
    sql = _sql(MIGRATION)
    do = sql[sql.index("do $$"):]
    assert sql.index("revoke ") < sql.index("do $$") < sql.rindex("commit;")
    assert "raise exception" in do
    assert "has_table_privilege(r, t, p)" in do
    assert "has_any_column_privilege(r, t, p)" in do
    assert "information_schema.role_table_grants" in do
    assert "g.grantee = 'public'" in do
    for n in TABLES:
        assert do.count("'public." + n + "'") == 1
        assert "'" + n + "'" in do
    assert "array['anon', 'authenticated']" in do
    for p in WRITE:
        assert "'" + p + "'" in do


def test_061_verification_is_one_short_read_only_query():
    raw = VERIFY.read_text(encoding="utf-8")
    sql = _sql(VERIFY)
    assert sql.count(";") == 1 and sql.endswith(";")
    assert sql.startswith("select ")
    assert len(sql.splitlines()) == 1
    for n in TABLES:
        assert "'" + n + "'" in sql
    assert "grantee in ('anon', 'authenticated', 'public')" in sql
    assert not raw.lstrip().startswith("+") and "\n+" not in raw
    for word in ("delete", "drop", "alter", "create", "grant", "revoke", "truncate", "insert", "update"):
        assert not re.search(rf"\b{word}\b", sql), word
