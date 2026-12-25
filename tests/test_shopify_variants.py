"""Shopify items track one pinned variant and never substitute another one's price."""

import asyncio
import json

import pytest

from tracker.extractors import auto_extract
from tracker.fetchers.http import http_status_error
from tracker.models import FetchResult

VARIANTS = [
    {"id": 101, "title": "i5 / Barebone", "price": "459.00"},
    {"id": 102, "title": "i5 / 32GB", "price": "879.00"},
    {"id": 105, "title": "i9-12900H / Barebone", "price": "549.00", "price_currency": "EUR"},
]
PRODUCT_JSON = json.dumps({"product": {"title": "MS-01", "variants": VARIANTS}})
# The product page's own structured data: the default (cheapest) variant's price.
PAGE = ('<script type="application/ld+json">'
        '{"@type":"Product","offers":{"price":"439.00","priceCurrency":"EUR"}}</script>')


def _extract(config, *, json_data=PRODUCT_JSON, html=PAGE):
    fr = FetchResult(url="https://shop.example/products/ms-01", status_code=200,
                     html=html, json_data=json_data)
    return asyncio.run(auto_extract(fr, {"type": "shopify", **config}))


def test_pinned_variant_found_by_id_even_after_reorder():
    reordered = json.dumps({"product": {"variants": list(reversed(VARIANTS))}})
    r = _extract({"variant_id": "105", "variant_index": 2}, json_data=reordered)
    assert r.value == "549.00" and r.error is None
    assert r.extra["variant"] == "i9-12900H / Barebone" and r.extra["variant_id"] == "105"
    assert r.extra["currency"] == "EUR"  # from the variant: the page may not have loaded


def test_removed_variant_is_an_error_not_another_price():
    r = _extract({"variant_id": "999", "variant_title": "i9-13900H / Barebone"})
    assert r.value is None
    assert "i9-13900H / Barebone" in r.error


@pytest.mark.parametrize("config", [{"variant_id": "105"}, {"variant_index": 2}])
def test_pinned_variant_never_falls_back_to_page_price(config):
    r = _extract(config, json_data="")  # product JSON rate limited; page still loaded
    assert r.value is None and r.error
    assert "439" not in (r.value or "")


def test_legacy_index_out_of_range_is_an_error():
    r = _extract({"variant_index": 7})
    assert r.value is None and r.error


def test_unpinned_item_still_uses_page_price_when_json_missing():
    r = _extract({}, json_data="")
    assert float(r.value) == 439.0 and r.error is None


def test_unpinned_item_reads_first_variant():
    r = _extract({})
    assert r.value == "459.00" and r.extra["variant_id"] == "101"


@pytest.mark.parametrize("status,is_error", [(200, False), (404, False), (429, True),
                                             (500, True), (503, True)])
def test_rate_limits_and_server_errors_fail_the_fetch(status, is_error):
    assert bool(http_status_error(status)) is is_error


def _check_with(client, monkeypatch, fetch_result, **item_fields):
    import tracker.core as core

    class FakeFetcher:
        async def fetch(self, url, config=None):
            return fetch_result

    monkeypatch.setattr(core, "get_fetcher", lambda mode: FakeFetcher())
    return fetch_result


def test_unreadable_pinned_variant_records_failed_check(client, auth, monkeypatch):
    r = client.post("/items", json={"url": "https://shop.example/products/ms-01", "name": "v",
                                    "extractor_config": {"type": "shopify", "variant_id": "105"}},
                    headers=auth)
    item = r.json()
    ok = FetchResult(url=item["url"], status_code=200, html=PAGE, json_data=PRODUCT_JSON)
    _check_with(client, monkeypatch, ok)
    assert client.post(f"/items/{item['id']}/check", headers=auth).json()["new_value"] == "549.00"

    # Product data blocked: the check fails instead of recording the page's 439 or a blank.
    _check_with(client, monkeypatch, FetchResult(url=item["url"], status_code=200, html=PAGE))
    res = client.post(f"/items/{item['id']}/check", headers=auth).json()
    assert res["diff_type"] == "error"
    got = client.get(f"/items/{item['id']}", headers=auth).json()
    assert got["last_value"] == "549.00" and got["consecutive_errors"] == 1

    # Back to normal: same price, so no fake "back in stock" or price change.
    _check_with(client, monkeypatch, ok)
    res = client.post(f"/items/{item['id']}/check", headers=auth).json()
    assert res["changed"] is False
    snaps = client.get(f"/items/{item['id']}/snapshots", headers=auth).json()
    assert [s["fetch_status"] for s in snaps].count("error") == 1
    assert all(s["extracted_value"] in ("549.00", None) for s in snaps)


def test_shopify_fetch_reports_why_product_data_failed(monkeypatch):
    from tracker.fetchers import shopify as shop

    async def json_429(self, url, config=None):
        return FetchResult(url=url, status_code=429, error="Product data: Rate limited by the site (HTTP 429 Too Many Requests)")

    async def html_429(url, config=None):
        return FetchResult(url=url, status_code=429, html="local_rate_limited",
                           error=http_status_error(429))

    monkeypatch.setattr(shop.ShopifyFetcher, "_fetch_product_json", json_429)
    monkeypatch.setattr(shop._http_fetcher, "fetch", html_429)
    r = asyncio.run(shop.ShopifyFetcher().fetch("https://shop.example/products/ms-01"))
    assert r.error and "429" in r.error and "Product data" in r.error


class _FakeClient:
    def __init__(self, status, text=""):
        self.status, self.text = status, text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url):
        class R:
            pass
        r = R()
        r.status_code, r.text, r.headers = self.status, self.text, {}
        return r


def _fake_browser(monkeypatch, json_data="", error=None):
    import tracker.fetchers as registry
    calls = []

    class FakeBrowser:
        async def fetch(self, url, config=None):
            calls.append((url, config))
            return FetchResult(url=url, status_code=200, html=PAGE, json_data=json_data, error=error)

    real = registry.get_fetcher
    monkeypatch.setattr(registry, "get_fetcher",
                        lambda mode: FakeBrowser() if mode == "playwright" else real(mode))
    return calls


@pytest.mark.parametrize("status", [403, 429, 430])
def test_blocked_product_data_is_retried_in_browser(monkeypatch, status):
    from tracker.fetchers import shopify as shop

    monkeypatch.setattr(shop, "public_client", lambda **kw: _FakeClient(status, "local_rate_limited"))
    calls = _fake_browser(monkeypatch, json_data=PRODUCT_JSON)
    r = asyncio.run(shop.ShopifyFetcher()._fetch_product_json(
        "https://shop.example/products/ms-01?variant=105", {"item_id": "7"}))
    assert r.error is None and json.loads(r.html)["product"]["title"] == "MS-01"
    url, config = calls[0]
    assert url == "https://shop.example/products/ms-01?variant=105"
    assert config["in_page_fetch"] == "https://shop.example/products/ms-01.json"
    assert config["item_id"] == "7"


def test_browser_retry_failure_is_reported(monkeypatch):
    from tracker.fetchers import shopify as shop

    monkeypatch.setattr(shop, "public_client", lambda **kw: _FakeClient(429))
    _fake_browser(monkeypatch, error="HTTP 429 for https://shop.example/products/ms-01.json")
    r = asyncio.run(shop.ShopifyFetcher()._fetch_product_json("https://shop.example/products/ms-01"))
    assert r.error and "429" in r.error and "browser retry" in r.error


@pytest.mark.parametrize("status", [404, 500])
def test_other_failures_are_not_retried_in_browser(monkeypatch, status):
    from tracker.fetchers import shopify as shop

    monkeypatch.setattr(shop, "public_client", lambda **kw: _FakeClient(status))
    calls = _fake_browser(monkeypatch, json_data=PRODUCT_JSON)
    r = asyncio.run(shop.ShopifyFetcher()._fetch_product_json("https://shop.example/products/ms-01"))
    assert r.error and calls == []


def test_unblocked_shop_uses_plain_request(monkeypatch):
    from tracker.fetchers import shopify as shop

    monkeypatch.setattr(shop, "public_client", lambda **kw: _FakeClient(200, PRODUCT_JSON))
    calls = _fake_browser(monkeypatch)
    r = asyncio.run(shop.ShopifyFetcher()._fetch_product_json("https://shop.example/products/ms-01"))
    assert r.error is None and r.html == PRODUCT_JSON and calls == []


def test_in_page_fetch_gives_up_and_closes_context(monkeypatch):
    from tracker.fetchers import playwright as pw

    closed = []

    class Resp:
        status = 200

    class Page:
        async def goto(self, url, **kw):
            return Resp()

        async def evaluate(self, script, arg=None):
            await asyncio.Event().wait()  # a response that never finishes

        async def content(self):
            return PAGE

        async def screenshot(self, **kw):
            pass

    class Context:
        async def new_page(self):
            return Page()

        async def close(self):
            closed.append(True)

    async def no_check(url):
        return None

    async def ctx(self, item_id=None, proxy=None):
        return Context(), None

    async def ready(self):
        return None

    monkeypatch.setattr(pw, "require_public_url", no_check)
    monkeypatch.setattr(pw.PlaywrightFetcher, "_ensure_browser", ready)
    monkeypatch.setattr(pw.PlaywrightFetcher, "_get_context", ctx)
    monkeypatch.setattr(pw, "IN_PAGE_FETCH_TIMEOUT_MS", 10)  # backstop: 10ms + 5s

    r = asyncio.run(asyncio.wait_for(pw.PlaywrightFetcher().fetch(
        "https://shop.example/products/ms-01",
        {"in_page_fetch": "https://shop.example/products/ms-01.json"}), 15))
    assert r.error and r.json_data == "" and closed == [True]
