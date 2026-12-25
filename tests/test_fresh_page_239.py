"""Browsers check for a new page after a deploy (#239)."""

from fastapi.testclient import TestClient

from src.server.app import app


def test_the_page_and_its_scripts_are_checked_before_reuse():
    client = TestClient(app)
    for path in ("/visual/", "/visual/shop.js"):
        first = client.get(path)
        assert first.headers["cache-control"] == "no-cache"
        again = client.get(path, headers={"If-None-Match": first.headers["etag"]})
        assert again.status_code == 304
        assert again.headers["cache-control"] == "no-cache"
