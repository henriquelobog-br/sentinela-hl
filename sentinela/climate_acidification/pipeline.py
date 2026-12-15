"""Monta os registros (HOT publicado, BATS derivado, Mauna Loa), roda o canario do HOT e as travas contra o banco."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Optional

from .carbonate import CarbonateInput, compute
from .fetch import Fetched
from .parse import (
    AcidContractError,
    BatsBottle,
    mean_date,
    parse_bats_csv,
    parse_bats_info,
    parse_hot,
    parse_mlo,
)
from .sources import (
    BATS_CRUISE_KINDS,
    BATS_GOOD_FLAG,
    BATS_KEY,
    BATS_LAYER,
    BATS_MAX_DEPTH_M,
    BATS_METHOD,
    BATS_VARIABLES,
    DEFAULT_PHOSPHATE,
    DEFAULT_SILICATE,
    HOT_KEY,
    HOT_LAYER,
    HOT_METHOD,
    HOT_PRESSURE_DBAR,
    MLO_KEY,
    ORIGIN_DERIVED,
    ORIGIN_PUBLISHED,
    PYCO2SYS_VERSION,
    bats_doi,
)

# Canario: o PyCO2SYS tem de reproduzir o pH/pCO2 publicados pelo HOT (observado 15/12/2026: 0,0001 e 0,13).
CANARY_MAX_DPH = 0.001
CANARY_MAX_DPCO2 = 0.5
CANARY_MAX_DOMEGA = 0.02
# Travas de rebase (linhas com >= 24 meses de idade em relacao ao dado mais novo da serie).
REBASE_AGE_MONTHS = 24
TOL_PH = 0.002
TOL_CHEM = 2.0  # umol/kg (DIC/TA)
TOL_MLO = 0.2  # ppm
PROVISIONAL_DAYS = 365
MLO_PROVISIONAL_MONTHS = 12
FRESHNESS_DAYS = {HOT_KEY: 800, BATS_KEY: 420, MLO_KEY: 120}
BATS_MIN_CRUISES = 300
BATS_DERIVED_RANGE = {"ph": (7.8, 8.3), "pco2": (200.0, 600.0), "omega": (2.0, 5.5)}
TREND_SANITY = (-0.0030, -0.0005)  # pH/ano; publicado: HOT -0,0016 a -0,0019, BATS -0,0017

SERIES_COLUMNS = (
    "station_key", "cruise_id", "depth_layer", "cruise_kind", "sample_date", "n_samples", "temp_c", "salinity",
    "dic_umolkg", "ta_umolkg", "po4_umolkg", "si_umolkg", "nutrients_assumed", "ph_total_insitu", "ph_total_25c",
    "pco2_insitu_uatm", "omega_aragonite", "ph_measured_insitu", "ph_origin", "notes_codes", "method_ref",
    "source_url", "source_sha256", "source_version", "source_last_modified", "is_provisional",
)
MLO_COLUMNS = (
    "source_key", "obs_month", "co2_ppm", "co2_deseasonalized_ppm", "ndays", "interpolated", "source_url",
    "source_sha256", "source_last_modified", "is_provisional",
)


@dataclass
class GuardReport:
    errors: list[str] = field(default_factory=list)
    new_rows: int = 0
    revised_recent: int = 0


def iso_last_modified(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    try:
        return parsedate_to_datetime(raw).isoformat()
    except (TypeError, ValueError):
        return None


def _r(value: Optional[float], nd: int) -> Optional[float]:
    return None if value is None else round(value, nd)


def _provisional(records: list[dict[str, Any]]) -> None:
    if not records:
        return
    latest = max(date.fromisoformat(r["sample_date"]) for r in records)
    for r in records:
        r["is_provisional"] = (latest - date.fromisoformat(r["sample_date"])).days < PROVISIONAL_DAYS


# ---------------------------------------------------------------- HOT

def build_hot(fetched: Fetched) -> list[dict[str, Any]]:
    """So cruzeiros com quimica completa (DIC, TA, T, S, pH e pCO2 calculados); sem preencher lacunas."""
    product = parse_hot(fetched.text)
    out: list[dict[str, Any]] = []
    for row in product.rows:
        v = row.values
        if any(v[k] is None for k in ("temp", "sal", "DIC", "TA", "pHcalc_insitu", "pCO2calc_insitu")):
            continue
        assumed = v["phos"] is None or v["sil"] is None
        out.append({
            "station_key": HOT_KEY,
            "cruise_id": row.cruise,
            "depth_layer": HOT_LAYER,
            "cruise_kind": "hot",
            "sample_date": row.sample_date.isoformat(),
            "n_samples": None,
            "temp_c": _r(v["temp"], 3),
            "salinity": _r(v["sal"], 3),
            "dic_umolkg": _r(v["DIC"], 2),
            "ta_umolkg": _r(v["TA"], 2),
            "po4_umolkg": _r(v["phos"] if v["phos"] is not None else DEFAULT_PHOSPHATE, 3),
            "si_umolkg": _r(v["sil"] if v["sil"] is not None else DEFAULT_SILICATE, 3),
            "nutrients_assumed": assumed,
            "ph_total_insitu": _r(v["pHcalc_insitu"], 4),
            "ph_total_25c": _r(v["pHcalc_25C"], 4),
            "pco2_insitu_uatm": _r(v["pCO2calc_insitu"], 2),
            "omega_aragonite": _r(v["aragsatcalc_insitu"], 3),
            "ph_measured_insitu": _r(v["pHmeas_insitu"], 4),
            "ph_origin": ORIGIN_PUBLISHED,
            "notes_codes": row.notes or None,
            "method_ref": HOT_METHOD,
            "source_url": fetched.url,
            "source_sha256": fetched.sha256,
            "source_version": f"HOT surface CO2, last updated {product.last_updated}",
            "source_last_modified": iso_last_modified(fetched.last_modified),
            "is_provisional": False,
        })
    if len(out) < 300:
        raise AcidContractError(f"HOT: so {len(out)} cruzeiros com quimica completa")
    _provisional(out)
    return out


def hot_canary(records: list[dict[str, Any]]) -> tuple[list[str], str]:
    """Recalcula o HOT com o PyCO2SYS (mesmas opcoes do BATS). Divergencia = metodo/versao mudou: bloqueia."""
    hot = [r for r in records if r["station_key"] == HOT_KEY]
    if not hot:
        return ["canario HOT: nenhum cruzeiro para recalcular"], ""
    outs = compute([
        CarbonateInput(r["dic_umolkg"], r["ta_umolkg"], r["salinity"], r["temp_c"], HOT_PRESSURE_DBAR, r["po4_umolkg"], r["si_umolkg"])
        for r in hot
    ])
    dph = max(abs(o.ph_insitu - r["ph_total_insitu"]) for o, r in zip(outs, hot, strict=True))
    dpco2 = max(abs(o.pco2_insitu - r["pco2_insitu_uatm"]) for o, r in zip(outs, hot, strict=True))
    d25 = [abs(o.ph_25c - r["ph_total_25c"]) for o, r in zip(outs, hot, strict=True) if r["ph_total_25c"] is not None]
    dom = [abs(o.omega_aragonite - r["omega_aragonite"]) for o, r in zip(outs, hot, strict=True) if r["omega_aragonite"] is not None]
    d25m, domm = max(d25, default=0.0), max(dom, default=0.0)
    errors = []
    if dph > CANARY_MAX_DPH or d25m > CANARY_MAX_DPH:
        errors.append(f"canario HOT: |dpH| {max(dph, d25m):.4f} > {CANARY_MAX_DPH}")
    if dpco2 > CANARY_MAX_DPCO2:
        errors.append(f"canario HOT: |dpCO2| {dpco2:.2f} > {CANARY_MAX_DPCO2} uatm")
    if domm > CANARY_MAX_DOMEGA:
        errors.append(f"canario HOT: |dOmega| {domm:.3f} > {CANARY_MAX_DOMEGA}")
    info = (f"canario HOT PyCO2SYS {PYCO2SYS_VERSION} n={len(hot)} max|dpH_insitu|={dph:.4f} max|dpH_25C|={d25m:.4f} "
            f"max|dpCO2|={dpco2:.2f} max|dOmega|={domm:.3f}")
    return errors, info


# ---------------------------------------------------------------- BATS

def check_bats_info(info_text: str, version: int) -> str:
    info = parse_bats_info(info_text)
    if info["doi"].strip() != bats_doi(version):
        raise AcidContractError(f"BATS ERDDAP: DOI {info['doi']!r} nao e da versao {version}")
    missing = set(BATS_VARIABLES) - set(info["_variables"].split(","))
    if missing:
        raise AcidContractError(f"BATS ERDDAP: variaveis ausentes {sorted(missing)}")
    return info["time_coverage_end"]


def _good(b: BatsBottle, flag: str, col: str) -> Optional[float]:
    return b.values[col] if b.flags[flag] == BATS_GOOD_FLAG and b.values[col] is not None else None


def accept_bottle(b: BatsBottle) -> Optional[dict[str, Any]]:
    """Regra conservadora (flags oficiais): garrafa, profundidade, temperatura, DIC e TA com flag 2;
    salinidade de garrafa flag 2, senao CTD flag 2, senao descarta. Nutriente sem flag 2 => valor supletivo."""
    if b.flags["QF_bottle"] != BATS_GOOD_FLAG:
        return None
    depth = _good(b, "QF_Depth", "depth")
    temp = _good(b, "QF_Temp", "Temperature")
    dic = _good(b, "QF_DIC", "CO2")
    ta = _good(b, "QF_Alk", "Alkalinity")
    sal = _good(b, "QF_Salinity", "Salinity")
    if sal is None:
        sal = _good(b, "QF_CTD_Sal", "CTD_Salinity")
    if None in (depth, temp, dic, ta, sal) or not 0 <= depth <= BATS_MAX_DEPTH_M:  # type: ignore[operator]
        return None
    return {"time": b.time, "depth": depth, "temp": temp, "dic": dic, "ta": ta, "sal": sal,
            "po4": _good(b, "QF_PO4", "PO4"), "si": _good(b, "QF_Silicate", "Silicate")}


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs)


def build_bats(data: Fetched, *, version: int, issued: str) -> tuple[list[dict[str, Any]], str]:
    bottles = parse_bats_csv(data.text)
    groups: dict[int, list[dict[str, Any]]] = {}
    kinds: dict[int, set[str]] = {}
    for b in bottles:
        kinds.setdefault(b.cruise, set()).add(b.cruise_type)
        acc = accept_bottle(b)
        if acc is not None:
            groups.setdefault(b.cruise, []).append(acc)
    inputs: list[CarbonateInput] = []
    base: list[dict[str, Any]] = []
    for cruise in sorted(groups):
        if len(kinds[cruise]) != 1:
            raise AcidContractError(f"BATS: cruzeiro {cruise} com tipos diferentes {sorted(kinds[cruise])}")
        g = groups[cruise]
        po4 = [x["po4"] for x in g if x["po4"] is not None]
        si = [x["si"] for x in g if x["si"] is not None]
        rec = {
            "cruise": cruise, "kind": BATS_CRUISE_KINDS[next(iter(kinds[cruise]))], "date": mean_date([x["time"] for x in g]),
            "n": len(g), "depth": _mean([x["depth"] for x in g]), "temp": _mean([x["temp"] for x in g]),
            "sal": _mean([x["sal"] for x in g]), "dic": _mean([x["dic"] for x in g]), "ta": _mean([x["ta"] for x in g]),
            "po4": _mean(po4) if po4 else DEFAULT_PHOSPHATE, "si": _mean(si) if si else DEFAULT_SILICATE,
            "assumed": not po4 or not si,
        }
        base.append(rec)
        inputs.append(CarbonateInput(rec["dic"], rec["ta"], rec["sal"], rec["temp"], rec["depth"], rec["po4"], rec["si"]))
    if len(base) < BATS_MIN_CRUISES:
        raise AcidContractError(f"BATS: so {len(base)} cruzeiros aceitos (< {BATS_MIN_CRUISES})")
    outs = compute(inputs)
    version_label = f"BCO-DMO 3782 v{version} ({issued})"
    out: list[dict[str, Any]] = []
    for rec, o in zip(base, outs, strict=True):
        for name, val in (("ph", o.ph_insitu), ("pco2", o.pco2_insitu), ("omega", o.omega_aragonite)):
            lo, hi = BATS_DERIVED_RANGE[name]
            if not lo <= val <= hi:
                raise AcidContractError(f"BATS cruzeiro {rec['cruise']}: {name} derivado {val:.4f} fora de [{lo}, {hi}]")
        out.append({
            "station_key": BATS_KEY,
            "cruise_id": rec["cruise"],
            "depth_layer": BATS_LAYER,
            "cruise_kind": rec["kind"],
            "sample_date": rec["date"].isoformat(),
            "n_samples": rec["n"],
            "temp_c": round(rec["temp"], 3),
            "salinity": round(rec["sal"], 3),
            "dic_umolkg": round(rec["dic"], 2),
            "ta_umolkg": round(rec["ta"], 2),
            "po4_umolkg": round(rec["po4"], 3),
            "si_umolkg": round(rec["si"], 3),
            "nutrients_assumed": rec["assumed"],
            "ph_total_insitu": round(o.ph_insitu, 4),
            "ph_total_25c": round(o.ph_25c, 4),
            "pco2_insitu_uatm": round(o.pco2_insitu, 2),
            "omega_aragonite": round(o.omega_aragonite, 3),
            "ph_measured_insitu": None,
            "ph_origin": ORIGIN_DERIVED,
            "notes_codes": None,
            "method_ref": BATS_METHOD,
            "source_url": data.url,
            "source_sha256": data.sha256,
            "source_version": version_label,
            "source_last_modified": iso_last_modified(data.last_modified),
            "is_provisional": False,
        })
    _provisional(out)
    rejected = len(bottles) - sum(len(g) for g in groups.values())
    return out, f"BATS v{version} garrafas={len(bottles)} aceitas={len(bottles) - rejected} rejeitadas_por_flag={rejected} cruzeiros={len(out)}"


# ---------------------------------------------------------------- Mauna Loa

def build_mlo(fetched: Fetched) -> list[dict[str, Any]]:
    rows = parse_mlo(fetched.text)
    last = rows[-1].month
    out = []
    for r in rows:
        age = (last.year - r.month.year) * 12 + last.month - r.month.month
        out.append({
            "source_key": MLO_KEY,
            "obs_month": r.month.isoformat(),
            "co2_ppm": r.average,
            "co2_deseasonalized_ppm": r.deseasonalized,
            "ndays": r.ndays,
            "interpolated": r.interpolated,
            "source_url": fetched.url,
            "source_sha256": fetched.sha256,
            "source_last_modified": iso_last_modified(fetched.last_modified),
            "is_provisional": age < MLO_PROVISIONAL_MONTHS,
        })
    return out


# ---------------------------------------------------------------- travas

def _months_between(a: str, b: str) -> int:
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7])


def _changed(new: dict[str, Any], old: dict[str, Any], mlo: bool) -> tuple[bool, bool]:
    """(mudou acima da tolerancia, mudou qualquer coisa)."""
    if mlo:
        d = abs(new["co2_ppm"] - old["co2_ppm"])
        return d > TOL_MLO, d > 0
    over = abs(new["ph_total_insitu"] - old["ph_total_insitu"]) > TOL_PH or any(
        abs(new[c] - old[c]) > TOL_CHEM for c in ("dic_umolkg", "ta_umolkg")
    )
    anything = any(new[c] != old[c] for c in ("ph_total_insitu", "pco2_insitu_uatm", "dic_umolkg", "ta_umolkg"))
    return over, anything


def guard(records: list[dict[str, Any]], existing: dict[tuple[str, str], dict[str, Any]], *, accept_rebase: bool) -> dict[str, GuardReport]:
    """Fail-closed por serie (HOT_ALOHA, BATS, NOAA_GML_MLO). existing: (serie, chave) -> valores gravados com 'date'."""
    new_by: dict[str, dict[str, dict[str, Any]]] = {}
    for rec in records:
        mlo = "obs_month" in rec
        series = rec["source_key"] if mlo else rec["station_key"]
        key = rec["obs_month"] if mlo else str(rec["cruise_id"])
        new_by.setdefault(series, {})[key] = rec | {"date": rec["obs_month"] if mlo else rec["sample_date"]}
    old_by: dict[str, dict[str, dict[str, Any]]] = {}
    for (series, key), vals in existing.items():
        old_by.setdefault(series, {})[key] = vals
    reports: dict[str, GuardReport] = {}
    for series, new in new_by.items():
        rep = GuardReport()
        old = old_by.get(series, {})
        mlo = series == MLO_KEY
        latest_new = max(v["date"] for v in new.values())
        if old:
            latest_old = max(v["date"] for v in old.values())
            if latest_new < latest_old:
                rep.errors.append(f"{series}: fonte retrocedeu ({latest_new} < gravado {latest_old})")
            missing = sorted(set(old) - set(new))
            if missing and not accept_rebase:
                rep.errors.append(f"{series}: {len(missing)} registros gravados sumiram da fonte (ex.: {missing[0]})")
            old_changes = []
            for key, prev in old.items():
                if key not in new:
                    continue
                over, anything = _changed(new[key], prev, mlo)
                if _months_between(prev["date"], latest_new) >= REBASE_AGE_MONTHS:
                    if over:
                        old_changes.append(key)
                elif anything:
                    rep.revised_recent += 1
            if old_changes and not accept_rebase:
                rep.errors.append(
                    f"{series}: {len(old_changes)} registros antigos mudaram alem da tolerancia (ex.: {sorted(old_changes)[0]}); "
                    "possivel reprocessamento/nova versao - reexecute manualmente com accept_rebase apos revisar"
                )
        rep.new_rows = len(set(new) - set(old))
        reports[series] = rep
    for series in old_by:
        if series not in new_by and not accept_rebase:
            reports[series] = GuardReport(errors=[f"{series}: serie gravada sumiu da fonte"])
    return reports


def freshness(records: list[dict[str, Any]], today: date) -> list[str]:
    out = []
    for series, limit in FRESHNESS_DAYS.items():
        dates = [r.get("sample_date") or r.get("obs_month") for r in records if series in (r.get("station_key"), r.get("source_key"))]
        if not dates:
            continue
        age = (today - date.fromisoformat(max(dates))).days
        if age > limit:
            out.append(f"frescor: {series} ultimo dado {max(dates)} ({age} dias > {limit})")
    return out


def ph_trend_per_year(records: list[dict[str, Any]], station: str) -> Optional[float]:
    """Inclinacao OLS simples do pH in situ (so log/sanidade; o site usa regressao harmonica)."""
    pts = [(datetime.fromisoformat(r["sample_date"]).toordinal() / 365.25, r["ph_total_insitu"]) for r in records if r.get("station_key") == station]
    if len(pts) < 30:
        return None
    mx = sum(x for x, _ in pts) / len(pts)
    my = sum(y for _, y in pts) / len(pts)
    sxx = sum((x - mx) ** 2 for x, _ in pts)
    return sum((x - mx) * (y - my) for x, y in pts) / sxx


__all__ = [
    "GuardReport", "build_hot", "hot_canary", "check_bats_info", "accept_bottle", "build_bats", "build_mlo", "guard",
    "freshness", "ph_trend_per_year", "iso_last_modified", "SERIES_COLUMNS", "MLO_COLUMNS",
]
