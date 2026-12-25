"""Selenium fetcher — WebDriver-based browser automation."""

from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

from tracker.fetchers.base import BaseFetcher
from tracker.models import FetchResult
from tracker.netguard import (
    BROWSER_PROXY_BYPASS, guard_proxy_url, require_public_url_sync,
)

CONTEXT_DIR = "data/contexts"
SCREENSHOT_DIR = "data/screenshots"


class SeleniumFetcher(BaseFetcher):
    name = "selenium"

    def __init__(self) -> None:
        self._driver = None
        self._current_proxy: str | None = None

    def _ensure_driver(self, proxy: str | None = None) -> None:
        """Lazily create a headless Chrome WebDriver."""
        if self._driver and self._current_proxy == proxy:
            return
        if self._driver:
            self._driver.quit()
            self._driver = None
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options

        options = Options()
        options.add_argument("--headless=new")
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        if proxy:
            options.add_argument(f"--proxy-server={proxy}")
            options.add_argument(f"--proxy-bypass-list={BROWSER_PROXY_BYPASS}")

        self._driver = webdriver.Chrome(options=options)
        self._driver.set_page_load_timeout(30)
        self._driver.implicitly_wait(5)
        self._current_proxy = proxy

    def _sync_fetch(self, url: str, config: dict) -> FetchResult:
        """Synchronous fetch implementation run in a thread."""
        item_id = config.get("item_id")
        wait_selector = config.get("wait_selector")
        proxy_url = config.get("proxy")
        now = datetime.now(timezone.utc).isoformat()

        try:
            require_public_url_sync(url)
        except (ValueError, OSError) as e:
            return FetchResult(url=url, status_code=0, fetched_at=now, error=str(e) or type(e).__name__)

        try:
            self._ensure_driver(proxy=proxy_url)
        except Exception as e:
            return FetchResult(url=url, status_code=0, fetched_at=now,
                               error=f"WebDriver launch failed: {e}")

        try:
            # Load cookies before navigation
            if item_id:
                self._load_cookies(item_id, url)

            self._driver.get(url)

            # Execute browser steps
            browser_steps = config.get("browser_steps", [])
            for step in browser_steps:
                try:
                    self._execute_step(step)
                except Exception:
                    pass  # Continue on step failure

            if wait_selector:
                from selenium.webdriver.common.by import By
                from selenium.webdriver.support import expected_conditions as EC
                from selenium.webdriver.support.ui import WebDriverWait

                WebDriverWait(self._driver, 15).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, wait_selector))
                )
            elif not browser_steps:
                time.sleep(2)

            html = self._driver.page_source
            # Selenium does not expose HTTP status codes natively.
            status = 200

            # Take screenshot on demand (image tracking mode)
            screenshot_path = None
            if config.get("take_screenshot") and item_id:
                os.makedirs(SCREENSHOT_DIR, exist_ok=True)
                ts = now.replace(":", "-").replace("+", "")
                screenshot_path = os.path.join(SCREENSHOT_DIR, f"{item_id}_{ts}.png")
                self._driver.save_screenshot(screenshot_path)

            # Save cookies for persistence
            if item_id:
                self._save_cookies(item_id)

            return FetchResult(
                url=url, status_code=status, html=html,
                headers={}, fetched_at=now,
                screenshot_path=screenshot_path,
            )
        except Exception as e:
            # Screenshot on failure
            if item_id:
                try:
                    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
                    path = os.path.join(SCREENSHOT_DIR, f"{item_id}_fail.png")
                    self._driver.save_screenshot(path)
                except Exception:
                    pass
            return FetchResult(url=url, status_code=0, fetched_at=now, error=str(e) or type(e).__name__)

    async def fetch(self, url: str, config: dict | None = None) -> FetchResult:
        """Async wrapper that runs synchronous Selenium in a thread."""
        config = config or {}
        # The guard proxy (on this loop, chained to any item proxy) keeps the browser off
        # loopback/LAN hosts.
        try:
            config = {**config, "proxy": await guard_proxy_url(config.get("proxy"))}
        except ValueError as e:
            return FetchResult(url=url, status_code=0, error=str(e) or type(e).__name__,
                               fetched_at=datetime.now(timezone.utc).isoformat())
        return await asyncio.to_thread(self._sync_fetch, url, config)

    def _execute_step(self, step: dict) -> None:
        """Execute a single browser step."""
        from selenium.webdriver.common.action_chains import ActionChains
        from selenium.webdriver.common.by import By
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait

        action = step.get("action", "")
        selector = step.get("selector", "")
        value = step.get("value", "")

        if action == "click":
            self._driver.find_element(By.CSS_SELECTOR, selector).click()
        elif action == "type":
            el = self._driver.find_element(By.CSS_SELECTOR, selector)
            el.clear()
            el.send_keys(value)
        elif action == "js":
            self._driver.execute_script(value)
        elif action == "wait":
            time.sleep(float(value))
        elif action == "wait_for":
            WebDriverWait(self._driver, 15).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, selector))
            )
        elif action == "scroll":
            self._driver.execute_script(
                "window.scrollTo(0, document.body.scrollHeight)"
            )
        elif action == "press":
            key_attr = getattr(Keys, value.upper(), None)
            key = key_attr if key_attr else value
            ActionChains(self._driver).send_keys(key).perform()

    def _load_cookies(self, item_id: str, url: str) -> None:
        """Load cookies — must navigate to domain first for Selenium."""
        cookie_path = os.path.join(CONTEXT_DIR, str(item_id), "selenium_cookies.json")
        if not os.path.exists(cookie_path):
            return
        try:
            parsed = urlparse(url)
            self._driver.get(f"{parsed.scheme}://{parsed.netloc}")
            with open(cookie_path) as f:
                cookies = json.load(f)
            for cookie in cookies:
                # Selenium rejects cookies with certain fields
                for key in ("sameSite", "httpOnly", "expiry"):
                    cookie.pop(key, None)
                try:
                    self._driver.add_cookie(cookie)
                except Exception:
                    pass
        except Exception:
            pass

    def _save_cookies(self, item_id: str) -> None:
        """Persist cookies to data/contexts/{item_id}/selenium_cookies.json."""
        storage_dir = os.path.join(CONTEXT_DIR, str(item_id))
        os.makedirs(storage_dir, exist_ok=True)
        cookie_path = os.path.join(storage_dir, "selenium_cookies.json")
        cookies = self._driver.get_cookies()
        with open(cookie_path, "w") as f:
            json.dump(cookies, f)

    async def close(self) -> None:
        if self._driver:
            await asyncio.to_thread(self._driver.quit)
            self._driver = None
