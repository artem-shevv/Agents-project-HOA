import asyncio


async def test_busy_sqlite_writer_does_not_block_reads_or_the_event_loop(store):
    db = store.async_db
    lock = store.connection()
    connection = lock.__enter__()
    connection.execute("BEGIN IMMEDIATE")
    pending = asyncio.create_task(db.write("INSERT INTO metadata VALUES('async_probe','true')"))
    try:
        # WAL allows reading while the first writer holds the lock. A synchronous
        # second writer on the event loop would wait for busy_timeout instead.
        await asyncio.sleep(0)
        assert await asyncio.wait_for(db.one("SELECT 1 AS n"), timeout=2) == {"n": 1}
        assert not pending.done()
    finally:
        lock.__exit__(None, None, None)
        await asyncio.wait_for(pending, timeout=5)
    assert store.meta("async_probe") is True
