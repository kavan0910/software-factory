"""The overview and the console are one app: one build, served by the factory's own server on one port."""

from fastapi.testclient import TestClient

from swfactory.console.app import STATIC, create_app


def test_overview_at_root_console_at_console_api_unchanged(factory_root):
    assert (STATIC / "index.html").exists(), "the build is checked in"
    api = TestClient(create_app(factory_root))

    home = api.get("/")
    console = api.get("/console/")
    assert home.status_code == 200 and console.status_code == 200 and home.text == console.text  # one page

    bare = api.get("/console", follow_redirects=False)
    assert bare.status_code == 308 and bare.headers["location"] == "/console/"

    assert api.get("/console/runs/FACT-1").status_code == 200  # the console's own routes fall back to the app
    assert api.get("/plan.html").status_code == 200
    assert api.get("/api/blueprint").status_code == 200
    assert api.get("/no-such-page").status_code == 404  # nothing outside /console/ is a catch-all
    assert home.headers["cache-control"] == "no-cache" and console.headers["cache-control"] == "no-cache"


def test_every_asset_the_app_asks_for_is_served(factory_root):
    import re

    api = TestClient(create_app(factory_root))
    refs = re.findall(r'(?:src|href)="(/assets/[^"]+)"', api.get("/console/").text)
    assert refs
    for ref in refs:
        assert api.get(ref).status_code == 200, ref


def test_a_public_url_is_opt_in_and_only_that_address(factory_root):
    import pytest

    host = "box.example.ts.net"
    write = {"X-Factory": "1", "Origin": f"https://{host}:8446"}

    local = TestClient(create_app(factory_root))
    assert local.get("/", headers={"Host": host}).status_code == 400  # default: localhost only
    assert local.post("/api/line/pause", headers=write).status_code == 403

    api = TestClient(create_app(factory_root, public_url=f"https://{host}:8446/"))
    assert api.get("/", headers={"Host": host}).status_code == 200
    assert api.get("/", headers={"Host": "other.example.ts.net"}).status_code == 400
    assert api.post("/api/line/pause", headers={**write, "Origin": "https://evil.example"}).status_code == 403
    ok = api.post("/api/line/pause", headers={**write, "Host": host})
    assert ok.status_code != 403

    for bad in ("http://box.example.ts.net", "box.example.ts.net", "https://*.ts.net", "https://box.example.ts.net/x"):
        with pytest.raises(ValueError):
            create_app(factory_root, public_url=bad)


def test_several_public_urls_are_each_allowed(factory_root):
    private, public = "box.example.ts.net:8446", "box.example.ts.net:10000"
    api = TestClient(create_app(factory_root, public_url=[f"https://{private}", f"https://{public}"]))
    for origin in (private, public):
        r = api.post(
            "/api/auth/login",
            json={"email": "a@b.co", "password": "x"},
            headers={"X-Factory": "1", "Origin": f"https://{origin}", "Host": "box.example.ts.net"},
        )
        assert (
            r.status_code != 403 or "reload the console" in r.text
        )  # past the origin check: only the cookie is missing
    bad = api.post(
        "/api/auth/login",
        json={"email": "a@b.co", "password": "x"},
        headers={"X-Factory": "1", "Origin": "https://box.example.ts.net:9999", "Host": "box.example.ts.net"},
    )
    assert bad.status_code == 403 and "own origin" in bad.text
