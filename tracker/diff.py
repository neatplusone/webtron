"""Diff engine — price, content, and image comparison."""

from __future__ import annotations

import difflib

from tracker.models import DiffResult


def compute_diff(
    old_value: str | None, new_value: str | None, diff_mode: str = "price",
    checked_before: bool = True,
) -> DiffResult:
    """Compare old and new values, return a DiffResult.

    checked_before: whether an earlier check of the item succeeded. If not, a value now is
    just recorded; it isn't a change (and isn't "back in stock").
    """
    if old_value is None and new_value is None:
        return DiffResult(changed=False, diff_type="no_data")

    if old_value is None and not checked_before:
        return DiffResult(changed=False, diff_type="first_value", new_value=new_value)

    if old_value is None and new_value is not None:
        return DiffResult(
            changed=True, diff_type="back_in_stock",
            old_value=old_value, new_value=new_value,
        )

    if diff_mode == "image":
        return _image_diff(old_value, new_value)

    if old_value == new_value:
        return DiffResult(
            changed=False, diff_type="unchanged",
            old_value=old_value, new_value=new_value,
        )

    if diff_mode == "price":
        return _price_diff(old_value, new_value)
    return _content_diff(old_value, new_value)


def _price_diff(old_value: str | None, new_value: str | None) -> DiffResult:
    """Numeric price comparison."""
    try:
        old_f = float(old_value)
        new_f = float(new_value)
    except (ValueError, TypeError):
        # Not parseable as numbers, fall back to content diff
        return _content_diff(old_value, new_value)

    if old_f == 0:
        pct = 0.0
    else:
        pct = round((new_f - old_f) / old_f * 100, 2)

    if new_f < old_f:
        diff_type = "price_drop"
    elif new_f > old_f:
        diff_type = "price_rise"
    else:
        diff_type = "unchanged"

    return DiffResult(
        changed=new_f != old_f, diff_type=diff_type,
        old_value=old_value, new_value=new_value, pct_change=pct,
        diff_text=f"{old_value} → {new_value} ({pct:+.1f}%)",
    )


def _content_diff(old_value: str | None, new_value: str | None) -> DiffResult:
    """Text content diff with side-by-side alignment and char-level highlights."""
    old_lines = (old_value or "").splitlines()
    new_lines = (new_value or "").splitlines()
    if max(len(old_lines), len(new_lines)) > MAX_LINE_DIFF_LINES:
        return _coarse_content_diff(old_value, new_value, old_lines, new_lines)

    sm = difflib.SequenceMatcher(None, old_lines, new_lines)
    rows: list[dict] = []
    added: list[str] = []
    removed: list[str] = []
    added_count = 0
    removed_count = 0
    modified_count = 0
    unchanged_count = 0

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                rows.append({
                    "type": "equal",
                    "left_num": i1 + k + 1, "right_num": j1 + k + 1,
                    "left_text": old_lines[i1 + k],
                    "right_text": new_lines[j1 + k],
                    "left_segments": None, "right_segments": None,
                })
            unchanged_count += i2 - i1

        elif tag == "replace":
            old_chunk = old_lines[i1:i2]
            new_chunk = new_lines[j1:j2]
            pairs = max(len(old_chunk), len(new_chunk))
            for k in range(pairs):
                ol = old_chunk[k] if k < len(old_chunk) else ""
                nl = new_chunk[k] if k < len(new_chunk) else ""
                ls, rs = _char_diff(ol, nl)
                rows.append({
                    "type": "replace",
                    "left_num": (i1 + k + 1) if k < len(old_chunk) else None,
                    "right_num": (j1 + k + 1) if k < len(new_chunk) else None,
                    "left_text": ol, "right_text": nl,
                    "left_segments": ls, "right_segments": rs,
                })
            modified_count += pairs
            removed.extend(old_chunk)
            added.extend(new_chunk)

        elif tag == "delete":
            for k in range(i2 - i1):
                rows.append({
                    "type": "delete",
                    "left_num": i1 + k + 1, "right_num": None,
                    "left_text": old_lines[i1 + k], "right_text": "",
                    "left_segments": None, "right_segments": None,
                })
            removed_count += i2 - i1
            removed.extend(old_lines[i1:i2])

        elif tag == "insert":
            for k in range(j2 - j1):
                rows.append({
                    "type": "insert",
                    "left_num": None, "right_num": j1 + k + 1,
                    "left_text": "", "right_text": new_lines[j1 + k],
                    "left_segments": None, "right_segments": None,
                })
            added_count += j2 - j1
            added.extend(new_lines[j1:j2])

    # Legacy unified diff for backward compat (alerts/digests)
    diff_lines = list(difflib.unified_diff(
        (old_value or "").splitlines(keepends=True),
        (new_value or "").splitlines(keepends=True),
        lineterm="",
    ))

    return DiffResult(
        changed=bool(added or removed),
        diff_type="content_changed" if (added or removed) else "unchanged",
        old_value=old_value, new_value=new_value,
        added=added, removed=removed,
        diff_text="\n".join(diff_lines),
        side_by_side=rows,
        summary={
            "added": added_count, "removed": removed_count,
            "modified": modified_count, "unchanged": unchanged_count,
        },
    )


def _image_diff(old_path: str | None, new_path: str | None) -> DiffResult:
    """Compare two screenshot images using perceptual hashing."""
    import os

    if not new_path or not os.path.exists(new_path or ""):
        return DiffResult(
            changed=False, diff_type="no_data",
            old_value=old_path, new_value=new_path,
        )

    if not old_path or not os.path.exists(old_path or ""):
        return DiffResult(
            changed=True, diff_type="image_changed",
            old_value=old_path, new_value=new_path,
            image_similarity=0.0,
            diff_text="Initial screenshot captured",
        )

    try:
        from PIL import Image
        import imagehash

        old_img = Image.open(old_path)
        new_img = Image.open(new_path)

        old_hash = imagehash.phash(old_img)
        new_hash = imagehash.phash(new_img)

        distance = old_hash - new_hash
        similarity = float(max(0.0, 1.0 - (distance / 64.0)))

        changed = similarity < 0.95

        return DiffResult(
            changed=bool(changed),
            diff_type="image_changed" if changed else "unchanged",
            old_value=old_path,
            new_value=new_path,
            image_similarity=round(similarity, 4),
            diff_text=f"Image similarity: {similarity:.1%}" if changed else "",
        )
    except Exception as e:
        return DiffResult(
            changed=False, diff_type="error",
            old_value=old_path, new_value=new_path,
            error_message=f"Image comparison failed: {e}",
        )


def _coarse_content_diff(old_value, new_value, old_lines, new_lines) -> DiffResult:
    """Set-based added/removed lines for content too large for SequenceMatcher."""
    old_set, new_set = set(old_lines), set(new_lines)
    removed = [l for l in old_lines if l not in new_set]
    added = [l for l in new_lines if l not in old_set]
    return DiffResult(
        changed=bool(added or removed),
        diff_type="content_changed" if (added or removed) else "unchanged",
        old_value=old_value, new_value=new_value,
        added=added, removed=removed,
        diff_text="\n".join([f"-{l}" for l in removed] + [f"+{l}" for l in added]),
        summary={"added": len(added), "removed": len(removed), "modified": 0,
                 "unchanged": len(new_lines) - len(added)},
    )


# SequenceMatcher is roughly quadratic on long lines with many distinct characters, and
# lines come from remote pages, so highlight over-long lines as a whole instead.
MAX_CHAR_DIFF_LEN = 2000
# Same for whole pages: above this many lines per side, skip the aligned line diff.
MAX_LINE_DIFF_LINES = 5000


def _char_diff(old_line: str, new_line: str) -> tuple[list[dict], list[dict]]:
    """Character-level diff between two lines."""
    if len(old_line) > MAX_CHAR_DIFF_LEN or len(new_line) > MAX_CHAR_DIFF_LEN:
        return ([{"text": old_line, "hl": True}] if old_line else [],
                [{"text": new_line, "hl": True}] if new_line else [])
    sm = difflib.SequenceMatcher(None, old_line, new_line)
    left: list[dict] = []
    right: list[dict] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            left.append({"text": old_line[i1:i2], "hl": False})
            right.append({"text": new_line[j1:j2], "hl": False})
        elif tag == "replace":
            left.append({"text": old_line[i1:i2], "hl": True})
            right.append({"text": new_line[j1:j2], "hl": True})
        elif tag == "delete":
            left.append({"text": old_line[i1:i2], "hl": True})
        elif tag == "insert":
            right.append({"text": new_line[j1:j2], "hl": True})
    return left, right
