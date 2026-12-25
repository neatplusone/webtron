"""Playwright fetcher — headless browser with persistent context."""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone

from tracker.fetchers.base import BaseFetcher
from tracker.models import FetchResult
from tracker.netguard import BROWSER_PROXY_BYPASS, guard_proxy_url, require_public_url

CONTEXT_DIR = "data/contexts"
SCREENSHOT_DIR = "data/screenshots"
IN_PAGE_FETCH_TIMEOUT_MS = 20000


class PlaywrightFetcher(BaseFetcher):
    name = "playwright"

    def __init__(self) -> None:
        self._browser = None
        self._pw = None

    async def _ensure_browser(self) -> None:
        if self._browser:
            return
        from playwright.async_api import async_playwright
        self._pw = await async_playwright().start()
        headless = os.environ.get("PWDEBUG") != "1"
        # --no-sandbox + --disable-dev-shm-usage are required to run Chromium inside
        # containers (e.g. an unprivileged Proxmox LXC) where the namespace sandbox is
        # unavailable and /dev/shm is small. Mirrors selenium.py / puppeteer.py.
        self._browser = await self._pw.chromium.launch(
            headless=headless,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )

    async def _get_context(self, item_id: str | None = None, proxy: str | None = None):
        await self._ensure_browser()
        ctx_kwargs: dict = {}
        # Route everything (redirects, frames, fetch, websockets) through the guard proxy,
        # chained to the item's proxy if it has one, so pages can't reach loopback/LAN hosts.
        ctx_kwargs["proxy"] = {"server": await guard_proxy_url(proxy), "bypass": BROWSER_PROXY_BYPASS}
        if item_id:
            storage_dir = os.path.join(CONTEXT_DIR, str(item_id))
            os.makedirs(storage_dir, exist_ok=True)
            state_path = os.path.join(storage_dir, "state.json")
            if os.path.exists(state_path):
                return await self._browser.new_context(storage_state=state_path, **ctx_kwargs), state_path
            return await self._browser.new_context(**ctx_kwargs), state_path
        return await self._browser.new_context(**ctx_kwargs), None

    async def fetch(self, url: str, config: dict | None = None) -> FetchResult:
        config = config or {}
        item_id = config.get("item_id")
        wait_selector = config.get("wait_selector")
        now = datetime.now(timezone.utc).isoformat()

        try:
            await require_public_url(url)
        except (ValueError, OSError) as e:
            return FetchResult(url=url, status_code=0, fetched_at=now, error=str(e) or type(e).__name__)

        try:
            await self._ensure_browser()
        except Exception as e:
            return FetchResult(url=url, status_code=0, fetched_at=now,
                               error=f"Browser launch failed: {e}")

        context, state_path = None, None
        page = None
        try:
            proxy_url = config.get("proxy")
            context, state_path = await self._get_context(item_id, proxy=proxy_url)
            page = await context.new_page()

            resp = await page.goto(url, wait_until="domcontentloaded", timeout=30000)

            # Execute browser steps
            browser_steps = config.get("browser_steps", [])
            for step in browser_steps:
                try:
                    await self._execute_step(page, step)
                except Exception:
                    pass  # Continue on step failure

            # Request a same-origin resource from the loaded page (it carries the page's
            # cookies and browser fingerprint), e.g. a shop's product JSON.
            in_page = config.get("in_page_fetch")
            json_data, in_page_error = "", None
            if in_page:
                # The abort covers both the request and reading the body; wait_for is a
                # backstop in case the page itself stops responding.
                got = await asyncio.wait_for(page.evaluate(
                    """async ([u, ms]) => {
                      const c = new AbortController();
                      const t = setTimeout(() => c.abort(), ms);
                      try {
                        const r = await fetch(u, {credentials: 'same-origin', signal: c.signal});
                        return [r.status, await r.text()];
                      } finally { clearTimeout(t); }
                    }""", [in_page, IN_PAGE_FETCH_TIMEOUT_MS]), IN_PAGE_FETCH_TIMEOUT_MS / 1000 + 5)
                if got[0] == 200:
                    json_data = got[1]
                else:
                    in_page_error = f"HTTP {got[0]} for {in_page}"
            elif wait_selector:
                await page.wait_for_selector(wait_selector, timeout=15000)
            elif not browser_steps:
                await page.wait_for_timeout(2000)

            html = await page.content()
            status = resp.status if resp else 0

            # Take screenshot on demand (image tracking mode)
            screenshot_path = None
            if config.get("take_screenshot") and item_id:
                os.makedirs(SCREENSHOT_DIR, exist_ok=True)
                ts = now.replace(":", "-").replace("+", "")
                screenshot_path = os.path.join(SCREENSHOT_DIR, f"{item_id}_{ts}.png")
                await page.screenshot(path=screenshot_path, full_page=True)

            # Save context state for persistence
            if state_path:
                await context.storage_state(path=state_path)

            return FetchResult(
                url=url, status_code=status, html=html, json_data=json_data,
                headers={}, fetched_at=now,
                screenshot_path=screenshot_path, error=in_page_error,
            )
        except Exception as e:
            # Screenshot on failure
            screenshot_path = None
            if page and item_id:
                try:
                    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
                    screenshot_path = os.path.join(SCREENSHOT_DIR, f"{item_id}_fail.png")
                    await page.screenshot(path=screenshot_path)
                except Exception:
                    pass
            return FetchResult(
                url=url, status_code=0, fetched_at=now,
                # Some exceptions (e.g. TimeoutError) have no message; an empty error
                # would read as success.
                error=str(e) or f"{type(e).__name__} while loading the page",
            )
        finally:
            if context:
                await context.close()

    @staticmethod
    async def _execute_step(page, step: dict) -> None:
        """Execute a single browser step."""
        action = step.get("action", "")
        selector = step.get("selector", "")
        value = step.get("value", "")

        if action == "click":
            await page.click(selector, timeout=10000)
        elif action == "type":
            await page.fill(selector, value, timeout=10000)
        elif action == "js":
            await page.evaluate(value)
        elif action == "wait":
            ms = int(float(value) * 1000)
            await page.wait_for_timeout(ms)
        elif action == "wait_for":
            await page.wait_for_selector(selector, timeout=15000)
        elif action == "scroll":
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        elif action == "press":
            await page.keyboard.press(value)

    async def close(self) -> None:
        if self._browser:
            await self._browser.close()
            self._browser = None
        if self._pw:
            await self._pw.stop()
            self._pw = None
