import asyncio
import time

import pytest

from conftest import page
from tracker.extractors import pdf as pdf_mod
from tracker.extractors.jq import JqExtractor
from tracker.extractors.ld_json import LdJsonExtractor, find_ld_json_blocks

PRODUCT = '{"@type":"Product","offers":{"price":"9.99"}}'


def test_ld_json_finds_blocks_case_insensitively():
    html = f'<SCRIPT type="application/ld+json">{PRODUCT}</script><script>var x</script>'
    assert find_ld_json_blocks(html) == [PRODUCT]
    assert asyncio.run(LdJsonExtractor().extract(page(html))).value == "9.99"


@pytest.mark.parametrize("hostile", ["<script" * 200_000, "<script>" * 200_000,
                                     "<script type=x>a</script>" + "<script " * 200_000])
def test_ld_json_scan_is_linear(hostile):
    start = time.monotonic()
    find_ld_json_blocks(hostile)
    assert time.monotonic() - start < 1


def _jq(expr, src='{"a":{"b":5}}'):
    return asyncio.run(JqExtractor().extract(page(src), {"filter": expr}))


def test_jq_filters_still_work():
    assert _jq(".a.b").value == "5"
    assert _jq("def f: .a.b; f + 1").value == "6"


@pytest.mark.parametrize("expr", ["env", "$ENV", "env.JQ_TEST_SECRET", "$ENV.JQ_TEST_SECRET",
                                  ") | env | (.", ".a #\n) | env"])
def test_jq_cannot_read_environment(expr, monkeypatch):
    monkeypatch.setenv("JQ_TEST_SECRET", "s3cr3t")
    r = _jq(expr)
    assert "s3cr3t" not in str(r.value) + str(r.extra)


def _make_pdf(text: str) -> bytes:
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            None,
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode()
    out, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        if obj is None:
            obj = b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref


def test_pdf_parses_in_child_process():
    r = asyncio.run(pdf_mod._parse_pdf_isolated(_make_pdf("Price 42.50 EUR"), ""))
    assert r["total_pages"] == 1 and "42.50" in r["text"]


def test_pdf_garbage_raises():
    with pytest.raises(RuntimeError):
        asyncio.run(pdf_mod._parse_pdf_isolated(b"not a pdf", ""))


def _spy_on_child(monkeypatch):
    procs = []
    real = asyncio.create_subprocess_exec

    async def spy(*args, **kwargs):
        procs.append(await real(*args, **kwargs))
        return procs[-1]
    monkeypatch.setattr(pdf_mod.asyncio, "create_subprocess_exec", spy)
    return procs


def test_pdf_timeout_kills_child(monkeypatch):
    procs = _spy_on_child(monkeypatch)
    monkeypatch.setattr(pdf_mod, "PARSE_TIMEOUT", 0.01)
    with pytest.raises(RuntimeError, match="exceeded"):
        asyncio.run(pdf_mod._parse_pdf_isolated(_make_pdf("x"), ""))
    assert procs and procs[0].returncode is not None  # killed and reaped


def test_pdf_cancel_kills_child(monkeypatch):
    procs = _spy_on_child(monkeypatch)

    async def run():
        task = asyncio.create_task(pdf_mod._parse_pdf_isolated(_make_pdf("x"), ""))
        while not procs:
            await asyncio.sleep(0.001)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(run())
    assert procs[0].returncode is not None
