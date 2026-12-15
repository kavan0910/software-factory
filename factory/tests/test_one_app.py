"""The landing page and the console are one app: the factory's own server serves both on one port."""

from fastapi.testclient import TestClient

from swfactory.console.app import SITE, STATIC, create_app


def test_landing_at_root_console_at_console_api_unchanged(factory_root):
    assert (SITE / "index.html").exists() and (STATIC / "index.html").exists(), "both builds are checked in"
    api = TestClient(create_app(factory_root))

    home = api.get("/")
    assert home.status_code == 200 and "Software Factory" in home.text and "/console/assets/" not in home.text

    console = api.get("/console/")
    assert console.status_code == 200 and "/console/assets/" in console.text

    bare = api.get("/console", follow_redirects=False)
    assert bare.status_code == 308 and bare.headers["location"] == "/console/"

    assert api.get("/console/runs/FACT-1").status_code == 200  # the console's own routes fall back to its page
    assert api.get("/plan.html").status_code == 200
    assert api.get("/api/blueprint").status_code == 200
    assert api.get("/no-such-page").status_code == 404  # the landing page has no catch-all
    assert home.headers["cache-control"] == "no-cache" and console.headers["cache-control"] == "no-cache"


def test_every_asset_each_page_asks_for_is_served(factory_root):
    import re

    api = TestClient(create_app(factory_root))
    for page in ("/", "/console/"):
        html = api.get(page).text
        refs = re.findall(r'(?:src|href)="([^"]*assets/[^"]+)"', html)
        assert refs, page
        for ref in refs:
            url = ref if ref.startswith("/") else "/" + ref.removeprefix("./")
            assert api.get(url).status_code == 200, url
