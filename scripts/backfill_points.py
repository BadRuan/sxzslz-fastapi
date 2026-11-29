"""历史积分回填：按当前文章阅读/点赞与上传量一次性补分（幂等，可重复执行）

口径：Q=1、仅基础行为分，不计里程碑与日上限；只加累计总分，不动当日/当月分值。
每人一条 action=backfill 的流水，幂等键 backfill:{user_id}，重复执行自动跳过。
用法：uv run python scripts/backfill_points.py
"""

import asyncio
import sys
from pathlib import Path

from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.service.point import PointService  # noqa: E402
from app.settings import settings  # noqa: E402


async def main() -> None:
    engine = create_async_engine(settings.DATABASE_URL)
    try:
        async with AsyncSession(engine) as session:
            print(f"目标库: {engine.url.render_as_string(hide_password=True)}")
            report = await PointService(session).backfill()
            await session.commit()
    finally:
        await engine.dispose()

    print(f"{'用户':<20}{'文章':>6}{'文分':>8}{'图':>6}{'档':>6}{'上传分':>8}{'合计':>8}  跳过")
    for item in report.items:
        print(
            f"{item.nickname:<20}{item.articles:>6}{item.article_points:>8}"
            f"{item.images:>6}{item.documents:>6}{item.upload_points:>8}{item.points:>8}"
            f"  {'是' if item.skipped else '否'}"
        )
    print(f"\n新建流水 {report.created} 条，本次计入 {report.total_points} 分")


if __name__ == "__main__":
    asyncio.run(main())
