"""一次性迁移：建立积分系统表结构（点流水 / 点汇总），并给 user 补停用与登录字段。

幂等，可重复执行：
- ADD COLUMN IF NOT EXISTS / CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS：已存在则跳过
- 存量用户补 point_summary 0 行：仅在缺失时插入
- 存量 user 的 is_active 默认 TRUE，不会被二次改写

用法：uv run python scripts/migrate_add_points_system.py
"""

import asyncio
import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.settings import settings  # noqa: E402


async def migrate() -> None:
    engine = create_async_engine(settings.DATABASE_URL)
    try:
        async with engine.begin() as conn:
            print(f"目标库: {engine.url.render_as_string(hide_password=True)}")

            count = (await conn.execute(text('SELECT count(*) FROM "user"'))).scalar_one()
            print(f"[迁移前] user 行数={count}")

            # 1. user 增加停用 / 登录相关列
            await conn.execute(
                text(
                    'ALTER TABLE "user" ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE'
                )
            )
            await conn.execute(
                text('ALTER TABLE "user" ADD COLUMN IF NOT EXISTS last_login_date DATE')
            )
            await conn.execute(
                text(
                    'ALTER TABLE "user" ADD COLUMN IF NOT EXISTS login_streak INTEGER NOT NULL DEFAULT 0'
                )
            )

            # 2. 积分流水表
            await conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS point_record (
                        id SERIAL PRIMARY KEY,
                        user_id INTEGER NOT NULL,
                        action VARCHAR(40) NOT NULL,
                        source VARCHAR(20) NOT NULL DEFAULT 'behavior',
                        base_points INTEGER NOT NULL DEFAULT 0,
                        quality DOUBLE PRECISION NOT NULL DEFAULT 1.0,
                        points INTEGER NOT NULL DEFAULT 0,
                        article_id INTEGER,
                        operator_id INTEGER,
                        reason VARCHAR(200),
                        dedup_key VARCHAR(120) UNIQUE,
                        create_at TIMESTAMP NOT NULL DEFAULT now()
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_point_record_user_create "
                    "ON point_record (user_id, create_at)"
                )
            )
            await conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_point_record_create ON point_record (create_at)")
            )
            await conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_point_record_article ON point_record (article_id)"
                )
            )
            await conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_point_record_user_action_create "
                    "ON point_record (user_id, action, create_at)"
                )
            )

            # 3. 积分汇总表
            await conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS point_summary (
                        id SERIAL PRIMARY KEY,
                        user_id INTEGER NOT NULL UNIQUE,
                        total_points INTEGER NOT NULL DEFAULT 0,
                        day_points INTEGER NOT NULL DEFAULT 0,
                        month_points INTEGER NOT NULL DEFAULT 0,
                        day_key VARCHAR(10) NOT NULL DEFAULT '',
                        month_key VARCHAR(7) NOT NULL DEFAULT '',
                        update_at TIMESTAMP NOT NULL DEFAULT now()
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_point_summary_user_id "
                    "ON point_summary (user_id)"
                )
            )

            # 4. 存量用户补 0 分行，保证读数不必等待懒创建
            inserted = await conn.execute(
                text(
                    """
                    INSERT INTO point_summary (user_id, total_points, day_points, month_points, day_key, month_key, update_at)
                    SELECT u.id, 0, 0, 0, to_char(now(), 'YYYY-MM-DD'), to_char(now(), 'YYYY-MM'), now()
                    FROM "user" u
                    WHERE NOT EXISTS (SELECT 1 FROM point_summary s WHERE s.user_id = u.id)
                    """
                )
            )
            print(f"[迁移] 补充 point_summary {inserted.rowcount} 行")

            users = (await conn.execute(text('SELECT count(*) FROM "user"'))).scalar_one()
            summaries = (
                await conn.execute(text("SELECT count(*) FROM point_summary"))
            ).scalar_one()
            records = (await conn.execute(text("SELECT count(*) FROM point_record"))).scalar_one()
            print(f"[迁移后] user={users}, point_summary={summaries}, point_record={records}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(migrate())
