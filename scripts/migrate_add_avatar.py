"""存量库迁移：user 表新增可空 avatar_slug 列（头像）。

幂等：重复执行无副作用（已存在列则跳过）。
用法：uv run python scripts/migrate_add_avatar.py
需目标库连接串在 .env（DATABASE_URL），打印目标库信息供确认。
使用 create_async_engine：兼容 postgresql+asyncpg://（与主应用一致）。
"""

import asyncio
import sys
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.settings import settings  # noqa: E402


def _migrate_sync(conn) -> None:
    inspector = inspect(conn)
    if "user" in inspector.get_table_names():
        has_col = any(
            c["name"] == "avatar_slug" for c in inspector.get_columns("user")
        )
        if has_col:
            print("已存在 avatar_slug 列，跳过（幂等）")
        else:
            conn.execute(text('ALTER TABLE "user" ADD COLUMN avatar_slug VARCHAR(50)'))
            print('已添加 "user".avatar_slug 列（可空）')
    else:
        print("user 表不存在，跳过（幂等）")


async def _main() -> None:
    engine = create_async_engine(settings.DATABASE_URL)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(_migrate_sync)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    print(f"目标库: {settings.DATABASE_URL}（来自 .env，确认无误后执行）")
    asyncio.run(_main())
