from __future__ import annotations

import re
from pathlib import Path

import yaml

MIGRATION = Path("supabase/migrations/049_climate_merra2_monthly.sql")
WORKFLOW = Path(".github/workflows/climate-merra2-monthly.yml")
GH = "$" + "{{"


def sql() -> str:
    return " ".join(MIGRATION.read_text(encoding="utf-8").lower().split())


def test_049_follows_048():
    names = [p.name for p in sorted(Path("supabase/migrations").glob("*.sql"))]
    assert names.index(MIGRATION.name) == names.index("048_scientific_dashboard_seismic_coverage.sql") + 1
    # 049 deixou de ser a ultima com a 050 (Fase ENSO); a ordem 048 -> 049 continua garantida acima.
    assert names[-1] >= MIGRATION.name


def test_rls_closed_no_policies_no_browser_roles():
    s = sql()
    assert "alter table public.climate_merra2_monthly enable row level security" in s
    assert "revoke all on public.climate_merra2_monthly from public, anon, authenticated" in s
    assert "grant select, insert, update on public.climate_merra2_monthly to service_role" in s
    assert "create policy" not in s
    assert not re.search(r"\bto\s+(public|anon|authenticated)\b", s)
    grants = re.findall(r"grant [^;]*;", s)
    assert grants and all(g.rstrip(";").endswith("to service_role") for g in grants)
    assert "grant delete" not in s and "security definer" not in s and "create view" not in s


def test_schema_contract():
    s = sql()
    assert "unique (year_month, region_key, variable)" in s
    assert "area_weighted boolean not null default true" in s
    for col in ("year_month date", "region_label text", "collection_version text", "doi text",
                "value double precision not null", "unit text", "baseline_period text",
                "baseline_mean double precision", "anomaly double precision", "valid_cells integer",
                "total_cells integer", "granule_name text", "granule_url text",
                "source_updated_at timestamptz", "ingested_at timestamptz"):
        assert col in s, col
    assert "'t2m', 'prectotcorr', 'duexttau', 'totexttau'" in s
    assert "collection_version = '5.12.4'" in s
    # baseline honesto: ou tudo NULL ou 1991-2020 completo
    assert "baseline_period is null and baseline_mean is null and anomaly is null" in s


def test_workflow_contract():
    text = WORKFLOW.read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    on = wf.get("on") or wf.get(True)
    crons = [c["cron"] for c in on["schedule"]]
    assert {c.split()[2] for c in crons} == {"22", "28"}
    inputs = on["workflow_dispatch"]["inputs"]
    assert {"year_month", "dry_run"} <= set(inputs)
    assert wf["permissions"] == {"contents": "read"}
    env = wf["jobs"]["merra2-monthly"]["env"]
    assert env["SENTINELA_EARTHDATA_TOKEN"] == GH + " secrets.SENTINELA_EARTHDATA_TOKEN }}"
    assert env["SUPABASE_SERVICE_ROLE_KEY"].startswith(GH + " secrets.")
    assert env["SUPABASE_URL"] == "https://bugnxcgvnnxxfwnzskbm.supabase.co"
    for step in wf["jobs"]["merra2-monthly"]["steps"]:
        run = step.get("run", "")
        assert GH not in run  # inputs/secrets so via env (sem injecao de shell)
        assert "SENTINELA_EARTHDATA_TOKEN" not in run and "SERVICE_ROLE_KEY" not in run
        assert "set -x" not in run
    assert "VITE_" not in text


def test_workflow_scheduled_mode_only_for_schedule_without_inputs():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    step = next(s for s in wf["jobs"]["merra2-monthly"]["steps"] if "sentinela.cli.climate_merra2_monthly" in s.get("run", ""))
    assert step["env"]["EVENT_NAME"] == GH + " github.event_name }}"
    run = step["run"]
    assert 'if [ "${EVENT_NAME:-}" = "schedule" ] && [ -z "${INPUT_YEAR_MONTH:-}" ] && [ -z "${INPUT_THROUGH:-}" ]; then' in run
    assert run.count("--scheduled") == 1
