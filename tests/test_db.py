import asyncio
import os
import tempfile

import pytest

from tracker import db


def test_update_item_rejects_unknown_columns():
    async def run():
        await db.init_db(os.path.join(tempfile.mkdtemp(), "t.db"))
        try:
            with pytest.raises(ValueError):
                await db.update_item(1, **{'name" = 1, "url': "x"})
            with pytest.raises(ValueError):
                await db.update_item(1, id=5)
        finally:
            await db.close_db()

    saved = db._db  # the app's connection from the API tests
    try:
        asyncio.run(run())
    finally:
        db._db = saved
