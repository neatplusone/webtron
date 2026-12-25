"""Import historical price data from CSV into the tracker database.

Usage:
    .venv/bin/python import_historical.py
"""

import asyncio
import csv
import json
from pathlib import Path

import aiosqlite

CSV_PATH = Path(__file__).parent / "historical-import.csv"
DB_PATH = Path(__file__).parent / "data" / "tracker.db"


async def main():
    if not CSV_PATH.exists():
        print(f"CSV not found: {CSV_PATH}")
        return
    if not DB_PATH.exists():
        print(f"Database not found: {DB_PATH}")
        return

    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        # header: item_id, date1, date2, ..., item
        date_columns = header[1:-1]  # skip item_id and item
        rows = list(reader)

    print(f"CSV: {len(rows)} items, {len(date_columns)} dates")
    print(f"Dates: {', '.join(date_columns)}")

    inserted = 0
    skipped = 0

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA foreign_keys=ON")

        for row in rows:
            item_id = int(row[0])
            item_name = row[-1]

            # Verify item exists
            cursor = await db.execute("SELECT id FROM items WHERE id = ?", (item_id,))
            if not await cursor.fetchone():
                print(f"  SKIP item {item_id} ({item_name}) — not found in DB")
                continue

            for i, date_str in enumerate(date_columns):
                price = row[i + 1].strip()
                if not price:
                    continue

                fetched_at = f"{date_str}T12:00:00+00:00"

                # Check for existing snapshot (idempotent)
                cursor = await db.execute(
                    "SELECT id FROM snapshots WHERE item_id = ? AND fetched_at = ?",
                    (item_id, fetched_at),
                )
                if await cursor.fetchone():
                    skipped += 1
                    continue

                await db.execute(
                    """INSERT INTO snapshots
                       (item_id, fetched_at, extracted_value, extracted_extra, fetch_status)
                       VALUES (?, ?, ?, ?, ?)""",
                    (item_id, fetched_at, price, json.dumps({}), "ok"),
                )
                inserted += 1
                print(f"  {item_name} [{item_id}] @ {date_str}: {price}")

        await db.commit()

    print(f"\nDone: {inserted} snapshots inserted, {skipped} already existed")


if __name__ == "__main__":
    asyncio.run(main())
