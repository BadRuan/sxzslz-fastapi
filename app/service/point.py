"""积分服务：质量系数、等级、计分（含幂等与日内上限）

设计取舍（已与产品确认的简化）：
- 日内上限用「先求和再判断」实现，并发下同一用户可能轻微超过上限（见 shortcut 注释）
- 质量系数 Q 按动作发生时的赞/阅读量即时快照，不做历史回算
"""
import math
from datetime import date, datetime, time, timedelta
from typing import Dict, List, Literal, Optional, Tuple

from sqlmodel.ext.asyncio.session import AsyncSession

from app.dao.point import PointCrud, PointSummaryCrud
from app.dao.user import UserCrud
from app.model import PointRecord, PointSummary, User
from app.schema.common import PageResponse, page_response
from app.schema.point import (
    BackfillItemOut,
    BackfillReportOut,
    PointRecordOut,
    PointRulesOut,
    PointSummaryOut,
    RankingItemOut,
    RankingOut,
    RuleBehaviorOut,
    RuleLevelOut,
    RuleMilestoneOut,
    RuleMilestonesOut,
    RuleQualityOut,
    UserProfilePointsOut,
)
from app.service.operation_log import OperationService

# 等级阈值（累计积分下界, 名称）；最高档没有下一档
LEVELS: List[Tuple[int, str]] = [
    (0, "见习作者"),
    (100, "撰稿人"),
    (500, "活跃作者"),
    (2000, "优质作者"),
    (5000, "特约作者"),
    (10000, "社区元老"),
]

# 里程碑（阈值, 分值）；里程碑不乘质量系数
VIEW_MILESTONES: List[Tuple[int, int]] = [(50, 20), (200, 50), (500, 100), (1000, 300)]
LIKE_MILESTONES: List[Tuple[int, int]] = [(20, 30), (50, 80), (100, 200)]
PUBLISH_MILESTONES: List[Tuple[int, int]] = [(10, 50), (50, 200), (100, 500)]
STREAK_MILESTONES: List[Tuple[int, int]] = [(7, 20), (30, 100), (100, 500)]

# 展示用行为分规则（动作, 文案, 基础分, 每日上限）；与 actual 计分常量保持一致
BEHAVIORS: List[Tuple[str, str, int, Optional[int]]] = [
    ("publish", "发布文章", 10, None),
    ("receive_like", "文章被点赞", 5, 200),
    ("receive_view", "文章被阅读（每 5 次）", 1, 100),
    ("upload_image", "上传图片", 1, None),
    ("upload_document", "上传文档", 3, None),
    ("daily_login", "每日首次登录", 2, 2),
]
QUALITY_FORMULA = "Q = 1 + log10(1 + 2×点赞数 + 阅读数/5) / 10（封顶 2.0）"


def _to_milestones(items: List[Tuple[int, int]]) -> List[RuleMilestoneOut]:
    """把 (阈值, 分值) 常量转成响应模型"""
    return [RuleMilestoneOut(threshold=threshold, points=points) for threshold, points in items]


def quality_factor(like_count: int, view_count: int) -> float:
    """质量系数 Q = min(2, 1 + log10(1 + 2*赞 + 阅读/5) / 10)，保留 4 位小数"""
    raw = 1 + math.log10(1 + 2 * like_count + view_count / 5) / 10
    return round(min(2.0, raw), 4)


def level_of(total_points: int) -> Tuple[int, str, Optional[int]]:
    """按累计积分返回 (等级序号 1–6, 名称, 下一档门槛)；已满级时下一档为 None"""
    index, name = 0, LEVELS[0][1]
    for i, (threshold, label) in enumerate(LEVELS):
        if total_points >= threshold:
            index, name = i, label
    next_points = next((t for t, _ in LEVELS if t > total_points), None)
    return index + 1, name, next_points


def _period_points(summary: PointSummary, period: str) -> int:
    """按榜单周期取分值（day/month 的过期归零已由 DAO 查询条件保证）"""
    if period == "day":
        return summary.day_points
    if period == "month":
        return summary.month_points
    return summary.total_points


class PointService:
    """积分计分与查询"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.record_crud = PointCrud(session)
        self.summary_crud = PointSummaryCrud(session)

    def rules(self) -> PointRulesOut:
        """积分规则（纯装配，无 IO）：行为分、里程碑、等级、质量系数"""
        return PointRulesOut(
            behaviors=[
                RuleBehaviorOut(action=action, label=label, points=points, daily_cap=daily_cap)
                for action, label, points, daily_cap in BEHAVIORS
            ],
            milestones=RuleMilestonesOut(
                view=_to_milestones(VIEW_MILESTONES),
                like=_to_milestones(LIKE_MILESTONES),
                publish=_to_milestones(PUBLISH_MILESTONES),
                streak=_to_milestones(STREAK_MILESTONES),
            ),
            levels=[
                RuleLevelOut(threshold=threshold, name=name) for threshold, name in LEVELS
            ],
            quality=RuleQualityOut(formula=QUALITY_FORMULA, max=2.0),
        )

    async def award(
        self,
        user_id: int,
        action: str,
        base_points: int,
        *,
        source: Literal["behavior", "milestone", "admin"] = "behavior",
        article_id: Optional[int] = None,
        dedup_key: Optional[str] = None,
        quality: float = 1.0,
        daily_cap: Optional[int] = None,
        daily_actions: Optional[List[str]] = None,
    ) -> Optional[PointRecord]:
        """计分：幂等键重复、日内上限用尽时返回 None（不写流水、不动汇总）。

        quality 为质量系数（里程碑与管理调分传 1.0），基础分为正时最少计 1 分。
        """
        if dedup_key is not None and await self.record_crud.exists_dedup(dedup_key):
            return None

        points = round(base_points * quality)
        if base_points > 0:
            points = max(1, points)

        if daily_cap is not None:
            # shortcut: 先 SUM 再判断，非原子；并发计分同一用户时可能轻微超过日上限。
            # 若要严格封顶，改成带条件的原子 UPDATE 或按用户加行锁。
            actions = daily_actions or [action]
            since = datetime.combine(date.today(), time.min)
            used = 0
            for item in actions:
                used += await self.record_crud.sum_since(user_id, item, since)
            remaining = daily_cap - used
            if remaining <= 0:
                return None
            points = min(points, remaining)

        record = PointRecord(
            user_id=user_id,
            action=action,
            source=source,
            base_points=base_points,
            quality=quality,
            points=points,
            article_id=article_id,
            dedup_key=dedup_key,
        )
        await self.record_crud.add(record)
        await self.summary_crud.apply_delta(user_id, points)
        return record

    async def on_login(self, user: User) -> None:
        """每日登录 +2；连续登录天数与 7/30/100 天里程碑。

        当天已登录直接返回（last_login_date 是当日），避免重复加分与重复累加 streak。
        登录天数与里程碑都在这里落库，随请求事务一起提交。
        """
        today = date.today()
        if user.last_login_date == today:
            return
        if user.last_login_date == today - timedelta(days=1):
            user.login_streak += 1
        else:
            user.login_streak = 1
        user.last_login_date = today
        await self.award(
            user.id, "daily_login", 2, dedup_key=f"daily_login:{today.isoformat()}"
        )
        for threshold, points in STREAK_MILESTONES:
            if user.login_streak >= threshold:
                # 幂等键带日期：同一天的重复登录只加一次，跨天可再次触发
                await self.award(
                    user.id,
                    "login_streak_milestone",
                    points,
                    source="milestone",
                    dedup_key=f"user:{user.id}:streak:{threshold}:{today.isoformat()}",
                )

    async def summary_for(self, user_id: int) -> PointSummary:
        """取用户汇总（缺失时懒创建）"""
        return await self.summary_crud.ensure(user_id)

    async def summary(self, user: User) -> PointSummaryOut:
        """我的积分概览：总/日/月分、等级、下一等级、连续登录天数"""
        summary = await self.summary_crud.ensure(user.id)
        level, level_name, next_points = level_of(summary.total_points)
        return PointSummaryOut(
            total_points=summary.total_points,
            day_points=summary.day_points,
            month_points=summary.month_points,
            level=level,
            level_name=level_name,
            level_points=LEVELS[level - 1][0],
            next_level_points=next_points,
            login_streak=user.login_streak,
            # 与 day_points 同口径：当日所有得分（含里程碑与调分）都由 apply_delta 计入日累计
            today_points=summary.day_points,
        )

    async def on_article_published(self, user_id: int, article_id: int) -> None:
        """发布文章 +10；并检查累计发文里程碑（按未删文章数）"""
        await self.award(
            user_id,
            "publish",
            10,
            article_id=article_id,
            dedup_key=f"publish:{article_id}",
        )
        count = await self.record_crud.count_published_by_user(user_id)
        for threshold, points in PUBLISH_MILESTONES:
            if count >= threshold:
                await self.award(
                    user_id,
                    "publish_milestone",
                    points,
                    source="milestone",
                    dedup_key=f"user:{user_id}:publish:{threshold}",
                )

    async def on_like(
        self, user_id: int, article_id: int, like_count: int, view_count: int
    ) -> None:
        """文章被点赞 +5×Q（200/日）；并检查单篇获赞里程碑"""
        quality = quality_factor(like_count, view_count)
        await self.award(
            user_id,
            "receive_like",
            5,
            article_id=article_id,
            quality=quality,
            daily_cap=200,
            daily_actions=["receive_like"],
        )
        for threshold, points in LIKE_MILESTONES:
            if like_count >= threshold:
                await self.award(
                    user_id,
                    "like_milestone",
                    points,
                    source="milestone",
                    article_id=article_id,
                    dedup_key=f"article:{article_id}:like:{threshold}",
                )

    async def on_view(
        self, user_id: int, article_id: int, view_count: int, like_count: int
    ) -> None:
        """阅读每满 5 次 +1×Q（100/日）；并检查单篇阅读里程碑"""
        if view_count % 5 == 0:
            quality = quality_factor(like_count, view_count)
            # 幂等键含精确 view_count：并发自增命中同一个 n 时只计一次
            await self.award(
                user_id,
                "receive_view",
                1,
                article_id=article_id,
                dedup_key=f"article:{article_id}:view:{view_count}",
                quality=quality,
                daily_cap=100,
                daily_actions=["receive_view"],
            )
        for threshold, points in VIEW_MILESTONES:
            if view_count >= threshold:
                # 幂等键加 _milestone 前缀，避免与「第 50/200/500/1000 次阅读」的
                # 行为分键（article:{id}:view:{n}）在阈值处撞车而漏记里程碑
                await self.award(
                    user_id,
                    "view_milestone",
                    points,
                    source="milestone",
                    article_id=article_id,
                    dedup_key=f"article:{article_id}:view_milestone:{threshold}",
                )

    async def on_file_uploaded(
        self, user_id: int, kind: Literal["image", "document"]
    ) -> None:
        """上传图片 +1、文档 +3（仅新建记录时调用，去重命中不计分）"""
        if kind == "image":
            await self.award(user_id, "upload_image", 1)
        else:
            await self.award(user_id, "upload_document", 3)

    async def backfill(self) -> BackfillReportOut:
        """按当前数据快照一次性回填历史积分（Q=1、仅基础行为分、不计里程碑/日上限）

        幂等：每人一条 dedup_key=backfill:{user_id} 的流水；已存在或得分为 0 时跳过。
        只用 add_total_only 累加总分，不污染当日/当月分值。
        """
        counters: Dict[int, List[Tuple[int, int]]] = {}
        for user_id, views, likes in await self.record_crud.list_live_article_counters():
            counters.setdefault(user_id, []).append((views, likes))
        images = await self.record_crud.count_uploads_by_user("image")
        documents = await self.record_crud.count_uploads_by_user("document")
        users = await UserCrud(self.session).get_all()
        items: List[BackfillItemOut] = []
        created = 0
        for user in users:
            rows = counters.get(user.id, [])
            article_points = sum(10 + v // 5 + 5 * l for v, l in rows)
            image_count, document_count = images.get(user.id, 0), documents.get(user.id, 0)
            upload_points = image_count + document_count * 3
            points = article_points + upload_points
            skipped = points <= 0 or await self.record_crud.exists_dedup(f"backfill:{user.id}")
            if not skipped:
                await self.record_crud.add(
                    PointRecord(
                        user_id=user.id,
                        action="backfill",
                        source="backfill",
                        base_points=points,
                        points=points,
                        quality=1.0,
                        reason="历史数据回填（Q=1，仅基础行为分）",
                        dedup_key=f"backfill:{user.id}",
                    )
                )
                await self.summary_crud.add_total_only(user.id, points)
                created += 1
            items.append(
                BackfillItemOut(
                    user_id=user.id,
                    nickname=user.nickname,
                    articles=len(rows),
                    article_points=article_points,
                    images=image_count,
                    documents=document_count,
                    upload_points=upload_points,
                    points=points,
                    skipped=skipped,
                )
            )
        items.sort(key=lambda item: item.points, reverse=True)
        return BackfillReportOut(
            items=items,
            created=created,
            total_points=sum(item.points for item in items if not item.skipped),
        )

    async def profile_of(self, user_id: int) -> Optional[UserProfilePointsOut]:
        """他人积分概览；用户不存在返回 None（由路由转 404）"""
        user = await UserCrud(self.session).get_by_id(user_id)
        if user is None:
            return None
        summary = await self.summary_crud.ensure(user_id)
        level, level_name, _ = level_of(summary.total_points)
        return UserProfilePointsOut(
            user_id=user.id,
            nickname=user.nickname,
            slug=user.slug,
            total_points=summary.total_points,
            level=level,
            level_name=level_name,
            level_points=LEVELS[level - 1][0],
        )

    async def records(
        self, user_id: Optional[int], page: int, page_size: int
    ) -> PageResponse[PointRecordOut]:
        """分页查询积分流水（时间倒序）；user_id 为 None 时查全站"""
        rows, total = await self.record_crud.list_records(user_id, page, page_size)
        data = [PointRecordOut.model_validate(row) for row in rows]
        return page_response(data, total, page, page_size)

    async def ranking(self, period: Literal["day", "month", "total"], limit: int) -> RankingOut:
        """榜单：day/month 只看当期，total 看累计；rank 按返回顺序编号"""
        rows = await self.summary_crud.list_ranking(period, limit)
        items: List[RankingItemOut] = []
        for index, (summary, user) in enumerate(rows, start=1):
            level, level_name, _ = level_of(summary.total_points)
            items.append(
                RankingItemOut(
                    rank=index,
                    user_id=user.id,
                    nickname=user.nickname,
                    slug=user.slug,
                    points=_period_points(summary, period),
                    level=level,
                    level_name=level_name,
                    level_points=LEVELS[level - 1][0],
                )
            )
        return RankingOut(period=period, items=items)

    async def adjust(
        self,
        user_id: int,
        points: int,
        reason: str,
        *,
        operator_id: Optional[int] = None,
        operator_name: Optional[str] = None,
        client_ip: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Optional[PointRecordOut]:
        """管理员手工调分：写 admin 流水、同步汇总、记操作日志。

        扣分不会把总分/当日/当月扣成负数（按实际生效的 delta 计）。
        用户不存在返回 None（由路由转 404）。
        """
        user = await UserCrud(self.session).get_by_id(user_id)
        if user is None:
            return None
        record = PointRecord(
            user_id=user_id,
            action="admin_adjust",
            source="admin",
            base_points=points,
            points=points,
            operator_id=operator_id,
            reason=reason,
        )
        await self.record_crud.add(record)
        await self.summary_crud.apply_delta(user_id, points)
        await OperationService(self.session).log_operation(
            action="admin_adjust",
            object_type="points",
            object_id=str(user_id),
            object_name=user.nickname,
            operator_id=operator_id,
            operator_name=operator_name,
            message=f"{points:+d} 分：{reason}",
            client_ip=client_ip,
            user_agent=user_agent,
        )
        return PointRecordOut.model_validate(record)
