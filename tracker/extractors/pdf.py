"""PDF extractor — extract text from PDF documents."""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import sys

from tracker.extractors.base import BaseExtractor
from tracker.models import FetchResult, ExtractResult

# A remote PDF is attacker-controllable: bound download size, pages parsed, and parse
# time, and parse in a child process so a hostile file can't block the event loop.
MAX_PDF_BYTES = 20 * 1024 * 1024
MAX_PAGES = 100
PARSE_TIMEOUT = 20
MAX_TEXT_CHARS = 2_000_000
CHILD_MEMORY_BYTES = 1024 * 1024 * 1024
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _parse_page_range(pages_str: str, total: int) -> list[int]:
    """Parse a page range string like '1-5' or '2,4,6' into zero-based indices."""
    indices: list[int] = []
    for part in pages_str.split(","):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"^(\d+)\s*-\s*(\d+)$", part)
        if m:
            start = max(int(m.group(1)) - 1, 0)
            end = min(int(m.group(2)), total)
            indices.extend(range(start, end))
        else:
            try:
                idx = int(part) - 1
                if 0 <= idx < total:
                    indices.append(idx)
            except ValueError:
                pass
    return indices or list(range(total))


def _parse_pdf(pdf_bytes: bytes, pages_str: str) -> dict:
    """Synchronous parse; runs in the child process."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf_bytes))
    total_pages = len(reader.pages)
    if pages_str:
        page_indices = _parse_page_range(pages_str, total_pages)
    else:
        page_indices = list(range(total_pages))
    page_indices = page_indices[:MAX_PAGES]

    text_parts: list[str] = []
    for idx in page_indices:
        page_text = reader.pages[idx].extract_text() or ""
        if page_text.strip():
            text_parts.append(page_text)
    return {"total_pages": total_pages, "pages_extracted": len(page_indices),
            "text": "\n\n".join(text_parts)}


async def _parse_pdf_isolated(pdf_bytes: bytes, pages_str: str) -> dict:
    """Run _parse_pdf in a killable child process with a wall-clock limit."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "tracker.extractors.pdf", pages_str,
        cwd=_REPO_ROOT,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(pdf_bytes), PARSE_TIMEOUT)
    except asyncio.TimeoutError:
        raise RuntimeError(f"PDF parse exceeded {PARSE_TIMEOUT}s")
    finally:
        # Also covers cancellation of the calling task, not just the timeout.
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode != 0:
        lines = err.decode(errors="replace").strip().splitlines()
        raise RuntimeError(lines[-1] if lines else f"parser exited {proc.returncode}")
    return json.loads(out)


class PdfExtractor(BaseExtractor):
    name = "pdf"

    async def extract(
        self, fetch_result: FetchResult, config: dict | None = None,
    ) -> ExtractResult:
        config = config or {}
        pages_str = config.get("pages", "")

        if not fetch_result.url:
            return ExtractResult(extractor_used=self.name)

        try:
            pdf_bytes = await self._download_pdf(fetch_result.url)
        except Exception as e:
            return ExtractResult(
                extractor_used=self.name,
                extra={"error": f"PDF download failed: {e}"},
            )

        try:
            parsed = await _parse_pdf_isolated(pdf_bytes, pages_str)
            total_pages = parsed["total_pages"]
            text = parsed["text"]
            if not text.strip():
                return ExtractResult(
                    extractor_used=self.name,
                    extra={"page_count": total_pages, "error": "No text extracted"},
                )

            return ExtractResult(
                value=text,
                raw_match=text[:500],
                extractor_used=self.name,
                confidence=0.8,
                extra={"page_count": total_pages, "pages_extracted": parsed["pages_extracted"]},
            )
        except Exception as e:
            return ExtractResult(
                extractor_used=self.name,
                extra={"error": f"PDF parse failed: {e}"},
            )

    @staticmethod
    async def _download_pdf(url: str) -> bytes:
        """Download the PDF as raw bytes."""
        from tracker.netguard import public_client

        async with public_client(
            follow_redirects=True, timeout=30,
            headers={"User-Agent": "Webtron/0.1"},
        ) as client:
            async with client.stream("GET", url) as resp:
                resp.raise_for_status()
                declared = resp.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > MAX_PDF_BYTES:
                    raise ValueError(f"PDF larger than {MAX_PDF_BYTES} bytes")
                buf = bytearray()
                async for chunk in resp.aiter_bytes():
                    buf += chunk
                    if len(buf) > MAX_PDF_BYTES:
                        raise ValueError(f"PDF larger than {MAX_PDF_BYTES} bytes")
                return bytes(buf)


if __name__ == "__main__":
    # Child-process entry point used by _parse_pdf_isolated. Cap memory here rather than
    # via preexec_fn, which isn't safe in the threaded parent.
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (CHILD_MEMORY_BYTES, CHILD_MEMORY_BYTES))
    result = _parse_pdf(sys.stdin.buffer.read(), sys.argv[1] if len(sys.argv) > 1 else "")
    result["text"] = result["text"][:MAX_TEXT_CHARS]
    sys.stdout.write(json.dumps(result))
