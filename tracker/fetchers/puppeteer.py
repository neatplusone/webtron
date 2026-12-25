"""Puppeteer fetcher — headless browser via pyppeteer2."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from tracker.fetchers.base import BaseFetcher
from tracker.models import FetchResult
from tracker.netguard import BROWSER_PROXY_BYPASS, guard_proxy_url, require_public_url

CONTEXT_DIR = "data/contexts"
SCREENSHOT_DIR = "data/screenshots"


class PuppeteerFetcher(BaseFetcher):
    name = "puppeteer"

    def __init__(self) -> None:
        self._browser = None
        self._current_proxy: str | None = None

    async def _ensure_browser(self, proxy: str | None = None) -> None:
        if self._browser and self._current_proxy == proxy:
            return
        if self._browser:
            await self._browser.close()
            self._browser = None
        from pyppeteer import launch

        launch_args = ["--no-sandbox", "--disable-setuid-sandbox"]
        if proxy:
            launch_args += [f"--proxy-server={proxy}", f"--proxy-bypass-list={BROWSER_PROXY_BYPASS}"]
        headless = os.environ.get("PWDEBUG") != "1"
        self._browser = await launch(headless=headless, args=launch_args)
        self._current_proxy = proxy

    async def fetch(self, url: str, config: dict | None = None) -> FetchResult:
        config = config or {}
        item_id = config.get("item_id")
        wait_selector = config.get("wait_selector")
        now = datetime.now(timezone.utc).isoformat()

        try:
            await require_public_url(url)
            # The guard proxy (chained to any item proxy) keeps the browser off loopback/LAN.
            proxy_url = await guard_proxy_url(config.get("proxy"))
        except (ValueError, OSError) as e:
            return FetchResult(url=url, status_code=0, fetched_at=now, error=str(e) or type(e).__name__)

        try:
            await self._ensure_browser(proxy=proxy_url)
        except Exception as e:
            return FetchResult(url=url, status_code=0, fetched_at=now,
                               error=f"Browser launch failed: {e}")

        page = None
        try:
            page = await self._browser.newPage()

            # Load cookies from persistent storage
            if item_id:
                await self._load_cookies(page, item_id)

            resp = await page.goto(url, {
                "waitUntil": "domcontentloaded",
                "timeout": 30000,
            })

            # Execute browser steps
            browser_steps = config.get("browser_steps", [])
            for step in browser_steps:
                try:
                    await self._execute_step(page, step)
                except Exception:
                    pass  # Continue on step failure

            if wait_selector:
                await page.waitForSelector(wait_selector, {"timeout": 15000})
            elif not browser_steps:
                await page.waitFor(2000)

            html = await page.content()
            status = resp.status if resp else 0

            # Take screenshot on demand (image tracking mode)
            screenshot_path = None
            if config.get("take_screenshot") and item_id:
                os.makedirs(SCREENSHOT_DIR, exist_ok=True)
                ts = now.replace(":", "-").replace("+", "")
                screenshot_path = os.path.join(SCREENSHOT_DIR, f"{item_id}_{ts}.png")
                await page.screenshot({"path": screenshot_path, "fullPage": True})

            # Save cookies for persistence
            if item_id:
                await self._save_cookies(page, item_id)

            return FetchResult(
                url=url, status_code=status, html=html,
                headers={}, fetched_at=now,
                screenshot_path=screenshot_path,
            )
        except Exception as e:
            # Screenshot on failure
            if page and item_id:
                try:
                    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
                    path = os.path.join(SCREENSHOT_DIR, f"{item_id}_fail.png")
                    await page.screenshot({"path": path})
                except Exception:
                    pass
            return FetchResult(url=url, status_code=0, fetched_at=now, error=str(e) or type(e).__name__)
        finally:
            if page:
                await page.close()

    @staticmethod
    async def _execute_step(page, step: dict) -> None:
        """Execute a single browser step."""
        action = step.get("action", "")
        selector = step.get("selector", "")
        value = step.get("value", "")

        if action == "click":
            await page.click(selector)
        elif action == "type":
            await page.type(selector, value)
        elif action == "js":
            await page.evaluate(value)
        elif action == "wait":
            ms = int(float(value) * 1000)
            await page.waitFor(ms)
        elif action == "wait_for":
            await page.waitForSelector(selector, {"timeout": 15000})
        elif action == "scroll":
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        elif action == "press":
            await page.keyboard.press(value)

    @staticmethod
    async def _load_cookies(page, item_id: str) -> None:
        """Load cookies from data/contexts/{item_id}/pyppeteer_cookies.json."""
        cookie_path = os.path.join(CONTEXT_DIR, str(item_id), "pyppeteer_cookies.json")
        if not os.path.exists(cookie_path):
            return
        try:
            with open(cookie_path) as f:
                cookies = json.load(f)
            if cookies:
                await page.setCookie(*cookies)
        except Exception:
            pass

    @staticmethod
    async def _save_cookies(page, item_id: str) -> None:
        """Persist cookies to data/contexts/{item_id}/pyppeteer_cookies.json."""
        storage_dir = os.path.join(CONTEXT_DIR, str(item_id))
        os.makedirs(storage_dir, exist_ok=True)
        cookie_path = os.path.join(storage_dir, "pyppeteer_cookies.json")
        cookies = await page.cookies()
        with open(cookie_path, "w") as f:
            json.dump(cookies, f)

    async def close(self) -> None:
        if self._browser:
            await self._browser.close()
            self._browser = None
