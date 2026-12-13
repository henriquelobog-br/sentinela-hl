from __future__ import annotations

import logging

import httpx
import pytest

from sentinela.climate_reanalysis.earthdata import (
    EarthdataAuthError, EarthdataDownloader, EarthdataError, EarthdataHostError, redact,
)

TOKEN = "EDL-SYNTHETIC-TOKEN-0123456789abcdef"
URL = "https://data.gesdisc.earthdata.nasa.gov/data/MERRA2_MONTHLY/M2TMNXSLV.5.12.4/2026/MERRA2_400.tavgM_2d_slv_Nx.202610.nc4"
SIGNED = "https://d2b3c3wh8s6en5.cloudfront.net/x/MERRA2_400.tavgM_2d_slv_Nx.202610.nc4?Signature=abc"
HDF5 = b"\x89HDF\r\n\x1a\n" + b"\0" * 64


def make(handler, **kw):
    return EarthdataDownloader(TOKEN, client=httpx.Client(transport=httpx.MockTransport(handler)), **kw)


def test_bearer_only_to_gesdisc_and_follows_signed_redirect(tmp_path):
    seen = []

    def handler(req):
        seen.append((req.url.host, req.headers.get("authorization")))
        if req.url.host == "data.gesdisc.earthdata.nasa.gov":
            return httpx.Response(303, headers={"location": SIGNED})
        return httpx.Response(200, content=HDF5)

    res = make(handler).download(URL, tmp_path / "f.nc4")
    assert res.bytes == len(HDF5) and res.final_host == "d2b3c3wh8s6en5.cloudfront.net"
    assert seen[0] == ("data.gesdisc.earthdata.nasa.gov", f"Bearer {TOKEN}")
    assert seen[1] == ("d2b3c3wh8s6en5.cloudfront.net", None)


def test_redirect_to_unlisted_host_is_blocked_and_never_requested(tmp_path):
    hosts = []

    def handler(req):
        hosts.append(req.url.host)
        return httpx.Response(302, headers={"location": "https://evil.example.com/steal"})

    with pytest.raises(EarthdataHostError, match="evil.example.com") as exc:
        make(handler).download(URL, tmp_path / "f.nc4")
    assert hosts == ["data.gesdisc.earthdata.nasa.gov"]
    assert TOKEN not in str(exc.value)
    assert not (tmp_path / "f.nc4").exists()


def test_follows_single_urs_oauth_handshake_and_never_sends_token_to_cloudfront(tmp_path):
    seen = []

    def handler(req):
        seen.append((req.url.host, req.url.path, req.headers.get("authorization")))
        if req.url.host == "data.gesdisc.earthdata.nasa.gov" and req.url.path.startswith("/data/"):
            if req.headers.get("cookie") == "session=ok":
                return httpx.Response(303, headers={"location": SIGNED})
            return httpx.Response(
                302,
                headers={
                    "location": "https://urs.earthdata.nasa.gov/oauth/authorize?client_id=test&redirect_uri=https://data.gesdisc.earthdata.nasa.gov/login"
                },
            )
        if req.url.host == "urs.earthdata.nasa.gov":
            return httpx.Response(
                302,
                headers={"location": "https://data.gesdisc.earthdata.nasa.gov/login?code=abc"},
            )
        if req.url.host == "data.gesdisc.earthdata.nasa.gov" and req.url.path == "/login":
            return httpx.Response(
                302,
                headers={"location": URL, "set-cookie": "session=ok; Path=/"},
            )
        return httpx.Response(200, content=HDF5)

    res = make(handler).download(URL, tmp_path / "f.nc4")
    assert res.bytes == len(HDF5) and res.final_host == "d2b3c3wh8s6en5.cloudfront.net"
    assert seen[0][0] == "data.gesdisc.earthdata.nasa.gov" and seen[0][2] == f"Bearer {TOKEN}"
    assert seen[1] == ("urs.earthdata.nasa.gov", "/oauth/authorize", f"Bearer {TOKEN}")
    assert seen[-1] == ("d2b3c3wh8s6en5.cloudfront.net", "/x/MERRA2_400.tavgM_2d_slv_Nx.202610.nc4", None)


def test_urs_rejection_or_loop_fails_closed(tmp_path):
    def html_login(req):
        if req.url.host == "data.gesdisc.earthdata.nasa.gov":
            return httpx.Response(302, headers={"location": "https://urs.earthdata.nasa.gov/oauth/authorize?x=1"})
        return httpx.Response(200, text="<html>Earthdata Login</html>")

    with pytest.raises(EarthdataAuthError, match="EULA"):
        make(html_login).download(URL, tmp_path / "f.nc4")

    def loop_urs(req):
        return httpx.Response(302, headers={"location": "https://urs.earthdata.nasa.gov/oauth/authorize?x=1"})

    with pytest.raises(EarthdataAuthError, match="EULA"):
        make(loop_urs).download(URL, tmp_path / "g.nc4")


@pytest.mark.parametrize("bad", [
    "http://data.gesdisc.earthdata.nasa.gov/data/x.nc4",
    "https://user:pw@data.gesdisc.earthdata.nasa.gov/data/x.nc4",
    "https://data.gesdisc.earthdata.nasa.gov:8443/data/x.nc4",
    "https://d2b3c3wh8s6en5.cloudfront.net/x.nc4",
    "https://example.com/x.nc4",
])
def test_initial_url_allowlist(bad, tmp_path):
    def handler(req):
        raise AssertionError("nao deveria requisitar")

    with pytest.raises(EarthdataHostError):
        make(handler).download(bad, tmp_path / "f.nc4")


def test_http_downgrade_on_redirect_blocked(tmp_path):
    def handler(req):
        return httpx.Response(302, headers={"location": "http://data.gesdisc.earthdata.nasa.gov/x"})

    with pytest.raises(EarthdataHostError, match="esquema"):
        make(handler).download(URL, tmp_path / "f.nc4")


def test_401_and_non_hdf5_and_size_cap(tmp_path):
    with pytest.raises(EarthdataAuthError) as exc:
        make(lambda r: httpx.Response(401, text=f"bad token {TOKEN}")).download(URL, tmp_path / "a")
    assert TOKEN not in str(exc.value)
    with pytest.raises(EarthdataError, match="NetCDF4/HDF5"):
        make(lambda r: httpx.Response(200, content=b"<html>login</html>")).download(URL, tmp_path / "b")
    with pytest.raises(EarthdataError, match="limite"):
        make(lambda r: httpx.Response(200, content=HDF5), max_bytes=10).download(URL, tmp_path / "c")


def test_token_never_leaks_in_messages_or_logs(tmp_path, caplog, capsys):
    caplog.set_level(logging.DEBUG)

    def handler(req):
        raise httpx.ConnectError(f"boom {req.headers.get('authorization')}")

    with pytest.raises(EarthdataError) as exc:
        make(handler).download(URL, tmp_path / "f.nc4")
    out = capsys.readouterr()
    for text in (str(exc.value), repr(exc.value), caplog.text, out.out, out.err):
        assert TOKEN not in text
    assert exc.value.__cause__ is None


def test_missing_token_fails_closed():
    with pytest.raises(EarthdataAuthError):
        EarthdataDownloader("  ")


def test_default_client_ignores_netrc_and_redirects():
    d = EarthdataDownloader(TOKEN)
    assert d._client.trust_env is False
    assert d._client.follow_redirects is False


def test_redact():
    assert redact(f"a {TOKEN} b", TOKEN, None) == "a [REDACTED] b"
