from __future__ import annotations

from datetime import date

import httpx
import pytest

from sentinela.climate_reanalysis.catalog import COLLECTIONS
from sentinela.climate_reanalysis.cmr import (
    CMR_GRANULES_URL, CmrClient, CmrError, discover, latest_common_month, parse_granules,
)

TAG = {"M2TMNXSLV": "slv", "M2TMNXFLX": "flx", "M2TMNXAER": "aer"}


def entry(short: str, ym: str, *, host="data.gesdisc.earthdata.nasa.gov", concept=None, stream="400"):
    c = COLLECTIONS[short]
    name = f"MERRA2_{stream}.tavgM_2d_{TAG[short]}_Nx.{ym.replace('-', '')}.nc4"
    return {
        "producer_granule_id": name,
        "title": f"{short}.5.12.4:{name}",
        "time_start": f"{ym}-01T00:00:00.000Z",
        "updated": "2026-11-25T03:47:04.000Z",
        "collection_concept_id": concept or c.concept_id,
        "links": [
            {"rel": "http://esipfed.org/ns/fedsearch/1.1/data#",
             "href": f"https://{host}/data/MERRA2_MONTHLY/{short}.5.12.4/{ym[:4]}/{name}"},
            {"rel": "http://esipfed.org/ns/fedsearch/1.1/s3#",
             "href": f"s3://gesdisc-cumulus-prod-protected/MERRA2_MONTHLY/{short}.5.12.4/{ym[:4]}/{name}"},
            {"rel": "http://esipfed.org/ns/fedsearch/1.1/data#",
             "href": "https://search.earthdata.nasa.gov/search/granules?p=x"},
        ],
    }


def feed(*entries):
    return {"feed": {"entry": list(entries)}}


def test_parse_real_shape():
    g = parse_granules(feed(entry("M2TMNXSLV", "2026-10")), COLLECTIONS["M2TMNXSLV"])
    assert len(g) == 1
    assert g[0].granule_name == "MERRA2_400.tavgM_2d_slv_Nx.202610.nc4"
    assert g[0].url.startswith("https://data.gesdisc.earthdata.nasa.gov/data/MERRA2_MONTHLY/M2TMNXSLV.5.12.4/2026/")
    assert g[0].year_month == "2026-10" and g[0].updated.year == 2026


def test_parse_rejects_wrong_host_concept_and_tag():
    c = COLLECTIONS["M2TMNXSLV"]
    assert parse_granules(feed(entry("M2TMNXSLV", "2026-10", host="evil.example.com")), c) == []
    assert parse_granules(feed(entry("M2TMNXSLV", "2026-10", concept="C1-OTHER")), c) == []
    assert parse_granules(feed(entry("M2TMNXFLX", "2026-10")), c) == []
    with pytest.raises(CmrError):
        parse_granules({"nope": 1}, c)


def test_latest_common_month_and_staleness():
    slv = parse_granules(feed(entry("M2TMNXSLV", "2026-10")), COLLECTIONS["M2TMNXSLV"])[0]
    aer = parse_granules(feed(entry("M2TMNXAER", "2026-09")), COLLECTIONS["M2TMNXAER"])[0]
    assert latest_common_month([slv, aer], today=date(2026, 12, 13)) == "2026-09"
    # lag normal de 25-55 dias nao e tratado como defasagem (sem a janela quebrada de 45 dias)
    assert latest_common_month([slv], today=date(2026, 12, 24)) == "2026-10"
    with pytest.raises(CmrError, match="defasado"):
        latest_common_month([slv], today=date(2027, 3, 1))


def _transport(latest: dict[str, str]):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert str(request.url).startswith(CMR_GRANULES_URL)
        assert "authorization" not in request.headers
        short = request.url.params["short_name"]
        temporal = request.url.params.get("temporal")
        ym = temporal[:7] if temporal else latest[short]
        if ym > latest[short]:
            return httpx.Response(200, json=feed())
        return httpx.Response(200, json=feed(entry(short, ym)))

    return httpx.MockTransport(handler), seen


def test_discover_auto_picks_common_month():
    transport, seen = _transport({"M2TMNXSLV": "2026-10", "M2TMNXFLX": "2026-10", "M2TMNXAER": "2026-09"})
    cmr = CmrClient(httpx.Client(transport=transport))
    g = discover(cmr, None, today=date(2026, 12, 13))
    assert {x.year_month for x in g.values()} == {"2026-09"}
    assert all(r.url.params["version"] == "5.12.4" for r in seen)


def test_discover_explicit_month_not_yet_published():
    transport, _ = _transport({"M2TMNXSLV": "2026-10", "M2TMNXFLX": "2026-10", "M2TMNXAER": "2026-10"})
    cmr = CmrClient(httpx.Client(transport=transport))
    with pytest.raises(CmrError, match="ainda sem granulo"):
        discover(cmr, "2026-11", today=date(2026, 12, 13))


def test_cmr_http_error_is_wrapped():
    cmr = CmrClient(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503))))
    with pytest.raises(CmrError, match="503"):
        cmr.latest(COLLECTIONS["M2TMNXSLV"])
