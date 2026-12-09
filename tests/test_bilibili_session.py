from __future__ import annotations

import asyncio
import sys

import httpx
import pytest

from tests.support.loaders import _bili_root_package, _load_bili_new_module, _load_in_package


@pytest.fixture(scope="module")
def api():
    api_module = _load_bili_new_module("api")
    session = sys.modules[api_module.__name__ + ".session"]
    return session


@pytest.fixture(scope="module")
def bili():
    from types import SimpleNamespace

    api_module = _load_bili_new_module("api")
    package = _bili_root_package(api_module)
    return SimpleNamespace(
        client=api_module,
        poller=_load_in_package(package, "poller"),
        store=sys.modules[package + ".store"],
        models=sys.modules[package + ".models"],
    )


NAV = {
    "code": 0,
    "data": {
        "wbi_img": {
            "img_url": "https://i0.hdslb.com/bfs/wbi/" + "a" * 32 + ".png",
            "sub_url": "https://i0.hdslb.com/bfs/wbi/" + "b" * 32 + ".png",
        }
    },
}


def test_concurrent_risk_control_hits_share_one_refresh(api):
    """Ten requests hit -352 together; exactly one refresh must happen."""
    refreshes = 0
    signed_after_refresh = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal refreshes
        if request.url.host == "www.bilibili.com":
            return httpx.Response(
                200, text='<meta name="spm_prefix" content="333.999">'
            )
        if request.url.path.endswith("/ExClimbWuzhi"):
            return httpx.Response(200, json={"code": 0})
        if request.url.path == "/x/web-interface/nav":
            return httpx.Response(200, json=NAV)
        if request.url.path == "/probe":
            if "buvid3=fresh" not in request.headers.get("cookie", ""):
                return httpx.Response(200, json={"code": -352, "message": "risk"})
            signed_after_refresh.append(dict(request.url.params))
            return httpx.Response(200, json={"code": 0, "data": {}})
        return httpx.Response(404, json={"code": -404})

    session = api.BiliSession(transport=httpx.MockTransport(handler), min_interval=0)

    original = session.refresh_risk_cookies

    async def counting_refresh():
        nonlocal refreshes
        refreshes += 1
        await original()
        session.cookies.set("buvid3", "fresh", domain=".bilibili.com")

    session.refresh_risk_cookies = counting_refresh

    async def run():
        try:
            return await asyncio.gather(
                *(
                    session.get_json(
                        "https://api.bilibili.com/probe", label=f"probe{i}"
                    )
                    for i in range(10)
                )
            )
        finally:
            await session.aclose()

    results = asyncio.run(run())
    assert len(results) == 10
    assert refreshes == 1
    assert len(signed_after_refresh) == 10


def test_production_retry_path_shares_one_refresh_across_concurrent_hits(bili):
    """BiliApi._get_json_with_risk_retry (what space.py calls) shares the session's single refresh.

    Signed requests are re-signed after the refresh, and the WBI keys rotate once too.
    """
    risk_refreshes = 0
    nav_calls = 0
    retried = []

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal nav_calls
        if request.url.host == "www.bilibili.com":
            return httpx.Response(200, text="")
        if request.url.path.endswith("/ExClimbWuzhi"):
            return httpx.Response(200, json={"code": 0})
        if request.url.path == "/x/web-interface/nav":
            nav_calls += 1
            return httpx.Response(200, json=NAV)
        if request.url.path == "/probe":
            await asyncio.sleep(0.01)  # keep all ten in flight, so they hit -352 together
            if "buvid3=fresh" not in request.headers.get("cookie", ""):
                return httpx.Response(200, json={"code": -352, "message": "risk"})
            retried.append(dict(request.url.params))
            return httpx.Response(200, json={"code": 0, "data": {}})
        return httpx.Response(404, json={"code": -404})

    client = bili.client.BiliApi(transport=httpx.MockTransport(handler), min_interval=0)
    original = client.session.refresh_risk_cookies

    async def counting_refresh():
        nonlocal risk_refreshes
        risk_refreshes += 1
        await original()
        client.session.cookies.set("buvid3", "fresh", domain=".bilibili.com")

    client.session.refresh_risk_cookies = counting_refresh

    async def run():
        try:
            await client.ensure_wbi_keys()
            return await asyncio.gather(*(
                client._get_json_with_risk_retry(
                    "https://api.bilibili.com/probe", f"probe{i}",
                    params=client.sign({"mid": str(i)}), sign_params={"mid": str(i)},
                )
                for i in range(10)
            ))
        finally:
            await client.session.aclose()

    results = asyncio.run(run())
    assert len(results) == 10
    assert risk_refreshes == 1
    assert nav_calls == 2  # the initial keys, then one rotation shared by all ten retries
    assert sorted(params["mid"] for params in retried) == [str(i) for i in range(10)]
    assert all("w_rid" in params and "wts" in params for params in retried)


def test_risk_retry_reports_risk_control_when_it_persists(api):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.bilibili.com":
            return httpx.Response(200, text="")
        if request.url.path.endswith("/ExClimbWuzhi"):
            return httpx.Response(200, json={"code": 0})
        if request.url.path == "/probe":
            return httpx.Response(200, json={"code": -352, "message": "risk"})
        return httpx.Response(404)

    session = api.BiliSession(transport=httpx.MockTransport(handler), min_interval=0)

    async def run():
        try:
            await session.get_json("https://api.bilibili.com/probe", label="probe")
        finally:
            await session.aclose()

    with pytest.raises(api.BiliRiskControlError) as excinfo:
        asyncio.run(run())
    assert "BILI_SESSDATA/BILI_BUVID3" in str(excinfo.value)


def test_concurrent_wbi_rotation_happens_once(api):
    rotations = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal rotations
        if request.url.path == "/x/web-interface/nav":
            rotations += 1
            return httpx.Response(200, json=NAV)
        return httpx.Response(200, json={"code": 0})

    session = api.BiliSession(transport=httpx.MockTransport(handler), min_interval=0)

    async def run():
        try:
            await asyncio.gather(*(session.ensure_wbi_keys() for _ in range(10)))
        finally:
            await session.aclose()

    asyncio.run(run())
    assert rotations == 1


