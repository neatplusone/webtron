"""Tracker core — main facade that orchestrates fetch → extract → diff → save."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from tracker import db
from tracker.models import Item, Snapshot, DiffResult, FetchResult, ExtractResult
from tracker.fetchers import get_fetcher
from tracker.extractors import auto_extract
from tracker.diff import compute_diff
from tracker.filtering import apply_filters


class Tracker:
    """Main engine facade. Importable and usable standalone — no FastAPI required."""

    def __init__(self) -> None:
        self.scheduler = None
        self.alert_worker = None

    async def start(self, db_path: str = "data/tracker.db") -> None:
        """Initialize database and background services."""
        await db.init_db(db_path)

        # Scheduler (Phase 5)
        try:
            from tracker.scheduler import CheckScheduler
            self.scheduler = CheckScheduler(self)
            await self.scheduler.start()
        except ImportError:
            pass

        # Alert worker (Phase 6)
        try:
            from tracker.alerts.worker import AlertWorker
            self.alert_worker = AlertWorker()
            self.alert_worker.start()
        except ImportError:
            pass

    @staticmethod
    def _checked_before(item) -> bool:
        """Whether an earlier check succeeded: if not, a value now is the first one, not a return."""
        return bool(item.first_ok_at) or item.last_value is not None

    async def stop(self) -> None:
        """Shut down background services and database."""
        if self.scheduler:
            self.scheduler.stop()
        if self.alert_worker:
            self.alert_worker.stop()
        # Close all fetcher instances (browser processes, etc.)
        from tracker.fetchers import _instances
        for fetcher in _instances.values():
            if hasattr(fetcher, "close"):
                try:
                    await fetcher.close()
                except Exception:
                    pass
        await db.close_db()

    async def check_item(self, item_id: int) -> DiffResult:
        """Full pipeline: fetch → extract → diff → save snapshot → update item."""
        item = await db.get_item(item_id)
        if not item:
            raise ValueError(f"Item {item_id} not found")

        now = datetime.now(timezone.utc).isoformat()
        fetch_result = None
        extract_result = None

        try:
            # Fetch
            fetcher = get_fetcher(item.fetcher_mode)
            config = {**item.extractor_config, "item_id": str(item.id)}
            if item.tracking_mode == "image":
                config["take_screenshot"] = True
            fetch_result = await fetcher.fetch(item.url, config)

            if fetch_result.error:
                await db.save_snapshot(
                    item_id=item_id, fetch_status="error",
                    error_message=fetch_result.error,
                )
                consec = getattr(item, "consecutive_errors", 0) + 1
                err_update = dict(last_checked_at=now, consecutive_errors=consec)
                auto_pause_threshold = item.extractor_config.get("error_pause_threshold", 10)
                if consec >= auto_pause_threshold and item.active:
                    import logging
                    logging.getLogger("webtron").warning(
                        "Item %s auto-paused after %d consecutive errors", item_id, consec
                    )
                    err_update["active"] = False
                    err_update["paused_reason"] = "errors"
                    if self.scheduler:
                        self.scheduler.remove_job(item_id)
                await db.update_item(item_id, **err_update)
                return DiffResult(diff_type="error", error_message=fetch_result.error)

            if fetch_result.status_code == 304:
                await db.save_snapshot(
                    item_id=item_id, fetch_status="unchanged",
                    extracted_value=item.last_value,
                )
                await db.update_item(item_id, last_checked_at=now, last_pct_change=0,
                                     **({} if item.first_ok_at else {"first_ok_at": now}))
                return DiffResult(changed=False, diff_type="unchanged")

            # Image tracking mode — screenshot comparison, skip text extraction
            if item.tracking_mode == "image":
                screenshot_path = fetch_result.screenshot_path
                if not screenshot_path:
                    return DiffResult(
                        diff_type="error",
                        error_message="Image tracking requires a browser-based fetcher (Playwright, Puppeteer, or Selenium)",
                    )
                new_value = screenshot_path
                new_extra = {"image_path": screenshot_path, "extractor": "screenshot"}
                diff = await asyncio.to_thread(compute_diff, item.last_value, new_value, "image",
                                               self._checked_before(item))
                if diff.image_similarity is not None:
                    new_extra["image_similarity"] = diff.image_similarity
            else:
                # Extract
                extract_config = {**item.extractor_config, "tracking_mode": item.tracking_mode}
                extract_result = await auto_extract(fetch_result, extract_config)
                if extract_result.error:
                    # Handled by the except below: error snapshot + consecutive_errors.
                    raise RuntimeError(extract_result.error)
                new_value = extract_result.value
                new_extra = extract_result.extra
                if extract_result.extractor_used:
                    new_extra["extractor"] = extract_result.extractor_used

                # Filter (subtractive selectors + ignore text + text transforms)
                sub_sels = item.extractor_config.get("subtractive_selectors")
                ign_text = item.extractor_config.get("ignore_text")
                sort_lines = item.extractor_config.get("sort_lines", False)
                remove_dupes = item.extractor_config.get("remove_duplicates", False)
                trim_ws = item.extractor_config.get("trim_whitespace", False)
                if sub_sels or ign_text or sort_lines or remove_dupes or trim_ws:
                    new_value = apply_filters(
                        new_value,
                        fetch_result.html,
                        subtractive_selectors=sub_sels,
                        ignore_text=ign_text,
                        sort_lines=sort_lines,
                        remove_duplicates=remove_dupes,
                        trim_whitespace=trim_ws,
                    )

                # Diff
                diff = await asyncio.to_thread(compute_diff, item.last_value, new_value,
                                               item.tracking_mode, self._checked_before(item))

            # Filter direction — only trigger on added/removed changes
            filter_dir = item.extractor_config.get("filter_direction")
            if filter_dir and diff.changed and diff.diff_type == "content_changed":
                s = diff.summary
                if filter_dir == "added" and not s.get("added", 0):
                    diff = DiffResult(changed=False, diff_type="filtered")
                elif filter_dir == "removed" and not s.get("removed", 0):
                    diff = DiffResult(changed=False, diff_type="filtered")

            # Trigger text / block text — conditional alerts
            if diff.changed:
                trigger_text = item.extractor_config.get("trigger_text", [])
                block_text = item.extractor_config.get("text_should_not_be_present", [])

                if trigger_text:
                    if not any(t in (new_value or "") for t in trigger_text):
                        diff = DiffResult(changed=False, diff_type="filtered")

                if block_text:
                    if any(t in (new_value or "") for t in block_text):
                        diff = DiffResult(
                            changed=True, diff_type=diff.diff_type,
                            old_value=diff.old_value, new_value=diff.new_value,
                            pct_change=diff.pct_change, diff_text=diff.diff_text,
                            summary=diff.summary,
                        )

            # Compute raw_value for snapshot
            if item.tracking_mode == "image":
                raw_val = None
            elif item.tracking_mode == "content" and fetch_result.html:
                from bs4 import BeautifulSoup as _BS
                _soup = _BS(fetch_result.html, "html.parser")
                for _tag in _soup(["script", "style", "noscript"]):
                    _tag.decompose()
                raw_val = _soup.get_text(separator="\n", strip=True)
            else:
                raw_val = fetch_result.html[:10000] if fetch_result.html else None

            # Save snapshot
            await db.save_snapshot(
                item_id=item_id,
                raw_value=raw_val,
                extracted_value=new_value,
                extracted_extra=new_extra,
                fetch_status="ok",
                screenshot_path=fetch_result.screenshot_path,
            )

            # Trim snapshots if max_snapshots configured
            max_snapshots = item.extractor_config.get("max_snapshots", 0)
            if max_snapshots and max_snapshots > 0:
                await db.trim_snapshots(item_id, max_snapshots)

            # Update item (reset consecutive errors on success)
            update_fields = dict(
                last_checked_at=now,
                last_value=new_value,
                last_extra=new_extra,
                last_pct_change=diff.pct_change if diff.changed else 0,
            )
            if diff.changed:
                update_fields["last_changed_at"] = now
            if not item.first_ok_at:
                update_fields["first_ok_at"] = now
            if getattr(item, "consecutive_errors", 0) > 0:
                update_fields["consecutive_errors"] = 0
            await db.update_item(item_id, **update_fields)

            # Evaluate alert rules (Phase 6)
            if diff.changed:
                try:
                    from tracker.alerts import evaluate_rules, enqueue_alerts
                    events = evaluate_rules(item, diff)
                    if events:
                        await enqueue_alerts(item, events)
                except ImportError:
                    pass

            return diff

        except Exception as e:
            # Save error snapshot
            await db.save_snapshot(
                item_id=item_id, fetch_status="error",
                error_message=str(e),
            )
            # Increment consecutive errors
            consec = getattr(item, "consecutive_errors", 0) + 1
            update_fields = dict(last_checked_at=now, consecutive_errors=consec)
            auto_pause_threshold = item.extractor_config.get("error_pause_threshold", 10)
            if consec >= auto_pause_threshold and item.active:
                import logging
                logging.getLogger("webtron").warning(
                    "Item %s auto-paused after %d consecutive errors", item_id, consec
                )
                update_fields["active"] = False
                update_fields["paused_reason"] = "errors"
                if self.scheduler:
                    self.scheduler.remove_job(item_id)
            await db.update_item(item_id, **update_fields)
            return DiffResult(diff_type="error", error_message=str(e))

    async def detect_extractor(self, url: str) -> dict:
        """Auto-detect the best fetcher mode and extractor config for a URL."""
        # Try Shopify first
        from tracker.fetchers.shopify import ShopifyFetcher
        shopify = ShopifyFetcher()
        if await shopify.detect(url):
            import json as _json
            result = {"fetcher_mode": "shopify", "extractor_config": {"type": "shopify"}}
            fr = await shopify._fetch_product_json(url)
            if fr and not fr.error:
                try:
                    data = _json.loads(fr.html)
                    product = data.get("product", data)
                    result["page_title"] = product.get("title")
                    variants = product.get("variants", [])
                    if variants:
                        v = variants[0]
                        if v.get("price") is not None:
                            result["sample_value"] = str(v["price"])
                        stock = v.get("inventory_quantity")
                        if stock is not None:
                            result["sample_stock"] = str(stock)
                        result["variants"] = [
                            {"title": vr.get("title", f"Variant {i+1}"), "price": vr.get("price"), "id": vr.get("id")}
                            for i, vr in enumerate(variants)
                        ]
                    if product.get("currency"):
                        result["sample_currency"] = product["currency"]
                except Exception:
                    pass
            return result

        # Try WooCommerce
        from tracker.fetchers.woocommerce import WooCommerceFetcher
        woo = WooCommerceFetcher()
        if await woo.detect(url):
            import json as _json
            from tracker.extractors.woocommerce import _format_price
            result = {"fetcher_mode": "woocommerce", "extractor_config": {"type": "woocommerce"}}
            fr = await woo.fetch(url)
            if fr and not fr.error and fr.json_data:
                try:
                    data = _json.loads(fr.json_data)
                    result["page_title"] = data.get("name")
                    prices = data.get("prices", {})
                    currency = prices.get("currency_code")
                    if currency:
                        result["sample_currency"] = currency

                    variation_details = data.get("_variation_details", [])
                    if variation_details:
                        result["variants"] = []
                        for i, vd in enumerate(variation_details):
                            vp = _format_price(vd.get("prices", {}))
                            label = vd.get("variation") or f"Variant {i+1}"
                            result["variants"].append({"title": label, "price": vp, "id": vd.get("id")})
                        if result["variants"]:
                            result["sample_value"] = result["variants"][0].get("price")
                    else:
                        sample = _format_price(prices)
                        if sample:
                            result["sample_value"] = sample

                    if data.get("is_in_stock") is False:
                        result["sample_stock"] = "OutOfStock"
                except Exception:
                    pass
            return result

        # HTTP fetch + try LD+JSON
        from tracker.fetchers.http import HttpFetcher
        http = HttpFetcher()
        result = await http.fetch(url)
        if result.error:
            return {"fetcher_mode": "http", "extractor_config": {}, "error": result.error}

        # Extract page title while we have the HTML
        page_title = None
        if result.html:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(result.html, "html.parser")
            tag = soup.find("title")
            if tag:
                page_title = tag.get_text(strip=True)

        from tracker.extractors.ld_json import LdJsonExtractor
        ld = LdJsonExtractor()
        extract = await ld.extract(result)
        if extract.value is not None:
            ld_result = {
                "fetcher_mode": "http",
                "extractor_config": {"type": "ld_json"},
                "sample_value": extract.value,
                "page_title": page_title,
            }
            if extract.extra.get("stock"):
                ld_result["sample_stock"] = extract.extra["stock"]
            if extract.extra.get("currency"):
                ld_result["sample_currency"] = extract.extra["currency"]
            return ld_result

        # Try microdata (itemprop="price") — many e-commerce sites use this
        if result.html and soup:
            price_el = soup.find(attrs={"itemprop": "price"})
            if price_el:
                price_val = price_el.get("content") or price_el.get_text(strip=True)
                if price_val:
                    md_result = {
                        "fetcher_mode": "http",
                        "extractor_config": {"type": "css_selector", "selector": '[itemprop="price"]'},
                        "sample_value": price_val,
                        "page_title": page_title,
                    }
                    cur_el = soup.find(attrs={"itemprop": "priceCurrency"})
                    if cur_el:
                        md_result["sample_currency"] = cur_el.get("content") or cur_el.get_text(strip=True)
                    avail_el = soup.find(attrs={"itemprop": "availability"})
                    if avail_el:
                        href = avail_el.get("href", "") or avail_el.get("content", "")
                        if href:
                            md_result["sample_stock"] = href.rsplit("/", 1)[-1]
                    return md_result

        # Suggest CSS selector
        return {
            "fetcher_mode": "http",
            "extractor_config": {"type": "css_selector", "selector": ""},
            "note": "No structured data found — use CSS selector picker",
            "page_title": page_title,
        }
