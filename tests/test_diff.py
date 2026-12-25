import random
import string
import time

from tracker.diff import MAX_CHAR_DIFF_LEN, _char_diff, compute_diff


def test_char_diff_granular_for_short_lines():
    old, new = _char_diff("price 10", "price 12")
    assert len(old) > 1


def test_char_diff_capped_for_long_lines():
    a = "".join(random.choice(string.printable) for _ in range(MAX_CHAR_DIFF_LEN * 20))
    start = time.monotonic()
    old, new = _char_diff(a, a[::-1])
    assert time.monotonic() - start < 1
    assert old == [{"text": a, "hl": True}]


def test_large_content_uses_coarse_diff():
    old = "\n".join(f"line {i}" for i in range(20_000))
    new = old.replace("line 77\n", "line 77 changed\n")
    start = time.monotonic()
    d = compute_diff(old, new, diff_mode="content")
    assert time.monotonic() - start < 2
    assert d.added == ["line 77 changed"] and d.removed == ["line 77"]


def test_small_content_keeps_side_by_side():
    d = compute_diff("a\nb", "a\nc", diff_mode="content")
    assert d.changed and len(d.side_by_side) == 2
