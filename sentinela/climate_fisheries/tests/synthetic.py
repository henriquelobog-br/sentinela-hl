"""Zip sintetico no formato do Capture_AAAA.N.N.zip da FAO (para testes; valores inventados e pequenos)."""

from __future__ import annotations

import csv
import io
import zipfile

from sentinela.climate_fisheries.sources import AQUATIC_ANIMALS, INLAND_AREAS, MARINE_AREAS

COUNTRIES = [(f"{100 + i:03d}", f"C{chr(65 + i)}X", f"Country {i}") for i in range(12)]


def _csv(rows: list[dict[str, str]], header: list[str]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=header, lineterminator="\n", quoting=csv.QUOTE_ALL)
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def quantity_rows() -> list[tuple[str, str, str, str, int, float, str]]:
    rows = []
    for year in (1950, 1951, 1952):
        for i, (un, _, _) in enumerate(COUNTRIES):
            rows.append((un, "FIS", "27", "Q_tlw", year, 1000.0 * (i + 1), "A"))
        rows.append(("100", "FIS", "37", "Q_tlw", year, 50.0, "I"))
        rows.append(("101", "FIS", "61", "Q_tlw", year, 400.0, "E"))
        rows.append(("101", "FIS", "51", "Q_tlw", year, 300.0, ""))
        rows.append(("102", "FIS", "04", "Q_tlw", year, 9999.0, "A"))  # continental: fora
        rows.append(("102", "SWX", "27", "Q_tlw", year, 7777.0, "A"))  # alga: fora
        rows.append(("102", "WHX", "27", "Q_no_1", year, 3.0, "A"))  # unidades: fora
    rows.append(("103", "FIS", "48", "Q_tlw", 1952, 25.0, "A"))
    return rows


def build_zip(rows=None, *, species_extra=None, area_override=None, header=None) -> bytes:
    rows = quantity_rows() if rows is None else rows
    species = [
        {"3A_Code": "FIS", "Yearbook_Group_En": AQUATIC_ANIMALS},
        {"3A_Code": "SWX", "Yearbook_Group_En": "Algae (Aquatic plants)"},
        {"3A_Code": "WHX", "Yearbook_Group_En": "Other aquatic animals & products"},
    ] + (species_extra or [])
    areas = [{"Code": c, "InlandMarine_Group_En": "Marine areas"} for c in sorted(MARINE_AREAS | {"98", "99"})]
    areas += [{"Code": c, "InlandMarine_Group_En": "Inland waters"} for c in sorted(INLAND_AREAS)]
    for a in areas:
        if area_override and a["Code"] in area_override:
            a["InlandMarine_Group_En"] = area_override[a["Code"]]
    countries = [{"UN_Code": un, "ISO3_Code": iso, "Name_En": name} for un, iso, name in COUNTRIES]
    qh = header or ["COUNTRY.UN_CODE", "SPECIES.ALPHA_3_CODE", "AREA.CODE", "MEASURE", "PERIOD", "VALUE", "STATUS"]
    q = [dict(zip(qh, (str(v) for v in r))) for r in rows]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        zf.writestr("CL_FI_SPECIES_GROUPS.csv", "\ufeff" + _csv(species, ["3A_Code", "Yearbook_Group_En"]))
        zf.writestr("CL_FI_WATERAREA_GROUPS.csv", _csv(areas, ["Code", "InlandMarine_Group_En"]))
        zf.writestr("CL_FI_COUNTRY_GROUPS.csv", _csv(countries, ["UN_Code", "ISO3_Code", "Name_En"]))
        zf.writestr("Capture_Quantity.csv", _csv(q, qh))
    return out.getvalue()
