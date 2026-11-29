"""Durable queue dispatcher. API owns SQLite and runs all domain/ADK operations."""

import asyncio
import os

import httpx

from hoa.config import env


async def work():
    api = os.getenv("API_URL", "http://localhost:8000")
    secret = env("WORKER_SECRET")
    if len(secret) < 32:
        raise ValueError("Запустите настройку локальных секретов")
    async with httpx.AsyncClient(timeout=10) as client:
        while True:
            try:
                response = await client.post(api + "/internal/tick", headers={"X-Worker-Secret": secret})
                if response.status_code == 403:
                    raise RuntimeError("WORKER_SECRET не совпадает с настройкой API")
            except httpx.HTTPError:
                pass
            await asyncio.sleep(2)


def main():
    asyncio.run(work())


if __name__ == "__main__":
    main()
