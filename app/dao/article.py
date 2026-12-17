from typing import List, Literal, NamedTuple, Optional, Tuple
from datetime import date, datetime, timedelta
from sqlalchemy import and_, delete as sa_delete, exists, insert as sa_insert, or_
from sqlalchemy.orm import selectinload
from sqlmodel import select, func, desc, update
from sqlmodel.ext.asyncio.session import AsyncSession
from app.errors import ServiceError
from app.model import Article, ArticleCategory, Category
from app.schema.common import decode_cursor, encode_cursor
from app.utils.search import escape_like, split_terms


class CategoryStat(NamedTuple):
    """按分类聚合结果；同时满足 (name, count) 元组解包与 .name/.count 属性访问。"""

    name: str
    count: int


class ArticleCrud:
    # 数据库中允许为 NULL 的可空字段：显式传 null 表示清空
    NULLABLE_FIELDS = {"content", "cover_img_slug"}

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _with_relations(stmt):
        return stmt.options(
            selectinload(Article.categories),  # type: ignore
            selectinload(Article.user),  # type: ignore
        )

    async def get_by_slug(self, slug: str, include_deleted: bool = False) -> Optional[Article]:
        stmt = select(Article).where(Article.slug == slug)
        if not include_deleted:
            stmt = stmt.where(Article.is_deleted == False)  # noqa: E712
        result = await self.session.exec(self._with_relations(stmt))
        return result.first()

    async def list_paginated(
        self,
        page: int,
        page_size: int,
        category_id: Optional[int] = None,
        user_id: Optional[int] = None,
        is_deleted: bool = False,
        order_by_field: Literal["id", "create_at"] = "create_at",
        keyword: Optional[str] = None,
    ) -> Tuple[List[Article], int]:
        """is_deleted=False 只返回未删除文章（默认前台/后台列表）；
        is_deleted=True 只返回已删除文章（后台回收站）。

        order_by_field：'create_at'（默认，按发布时间倒序）/ 'id'（按发布 id 倒序）。
        keyword：仅按标题模糊过滤（多词空格分隔，AND；大小写不敏感）。
        """
        base = select(Article).where(Article.is_deleted == is_deleted)
        if user_id is not None:
            base = base.where(Article.user_id == user_id)
        if category_id is not None:
            # 查询仅走二级分类：精确匹配关联，不做一级分类子树聚合
            related = (
                select(ArticleCategory.article_id)
                .where(
                    ArticleCategory.article_id == Article.id,
                    ArticleCategory.category_id == category_id,
                )
            )
            base = base.where(exists(related))
        if keyword:
            # 仅匹配标题：多个词之间 AND，每个词都需出现在标题中
            for term in split_terms(keyword):
                pattern = f"%{escape_like(term)}%"
                base = base.where(Article.title.ilike(pattern, escape="\\"))

        count_stmt = select(func.count()).select_from(base.subquery())
        total: int = (await self.session.exec(count_stmt)).one()

        offset = (page - 1) * page_size
        sort_column = getattr(Article, order_by_field)  # type: ignore[arg-type]
        # 主排序列倒序；create_at 相同时用 id 倒序兜底，避免翻页出现重复/漏行
        order_clauses = [desc(sort_column)]
        if order_by_field != "id":
            order_clauses.append(desc(Article.id))
        data_stmt = self._with_relations(
            base.order_by(*order_clauses).offset(offset).limit(page_size)
        )
        result = await self.session.exec(data_stmt)
        return list(result.all()), total

    async def list_infinite(
        self,
        limit: int,
        cursor: Optional[str] = None,
        category_id: Optional[int] = None,
        user_id: Optional[int] = None,
        is_deleted: bool = False,
        order_by_field: Literal["id", "create_at"] = "create_at",
        keyword: Optional[str] = None,
    ) -> Tuple[List[Article], bool, Optional[str]]:
        """无限滚动分页：按 (order_by_field desc, id desc) 取 limit+1 条，
        多取的 1 条用于判断 has_more；游标基于 (create_at, id) 双键编码，
        保证翻页时无重复、无遗漏。

        返回 (items, has_more, next_cursor)；has_more 为 False 时 next_cursor 为 None。
        """
        base = select(Article).where(Article.is_deleted == is_deleted)
        if user_id is not None:
            base = base.where(Article.user_id == user_id)
        if category_id is not None:
            related = (
                select(ArticleCategory.article_id)
                .where(
                    ArticleCategory.article_id == Article.id,
                    ArticleCategory.category_id == category_id,
                )
            )
            base = base.where(exists(related))
        if keyword:
            for term in split_terms(keyword):
                pattern = f"%{escape_like(term)}%"
                base = base.where(Article.title.ilike(pattern, escape="\\"))

        if cursor:
            pos = decode_cursor(cursor)
            after_id = pos["id"]
            after_time = pos.get("create_at")
            sort_column = getattr(Article, order_by_field)  # type: ignore[arg-type]
            if order_by_field == "id":
                base = base.where(Article.id < after_id)
            else:
                # create_at desc, id desc：create_at 相等时 id 必须更小
                base = base.where(
                    (sort_column < after_time)
                    | ((sort_column == after_time) & (Article.id < after_id))  # type: ignore[arg-type]
                )

        sort_column = getattr(Article, order_by_field)  # type: ignore[arg-type]
        order_clauses = [desc(sort_column)]
        if order_by_field != "id":
            order_clauses.append(desc(Article.id))
        data_stmt = self._with_relations(
            base.order_by(*order_clauses).limit(limit + 1)
        )
        result = await self.session.exec(data_stmt)
        rows = list(result.all())

        has_more = len(rows) > limit
        items = rows[:limit]
        next_cursor: Optional[str] = None
        if has_more and items:
            last = items[-1]
            next_cursor = encode_cursor(last.create_at, last.id)
        return items, has_more, next_cursor

    async def search_paginated(
        self,
        terms: List[str],
        scope: Literal["all", "title", "content"],
        page: int,
        page_size: int,
        category_id: Optional[int] = None,
    ) -> Tuple[List[Article], int]:
        """标题/正文关键词搜索：多个词之间 AND（每个词命中任一搜索字段即可）；
        结果统一按发布时间倒序（create_at desc, id desc），不做相关度排序。"""
        if not terms:
            return [], 0

        base = select(Article).where(Article.is_deleted == False)  # noqa: E712
        if category_id is not None:
            # 与列表一致：仅二级分类精确匹配
            related = (
                select(ArticleCategory.article_id)
                .where(
                    ArticleCategory.article_id == Article.id,
                    ArticleCategory.category_id == category_id,
                )
            )
            base = base.where(exists(related))

        term_conditions = []
        for term in terms:
            pattern = f"%{escape_like(term)}%"
            fields = []
            if scope in ("all", "title"):
                fields.append(Article.title.ilike(pattern, escape="\\"))
            if scope in ("all", "content"):
                fields.append(Article.content.ilike(pattern, escape="\\"))
            term_conditions.append(or_(*fields))
        base = base.where(and_(*term_conditions))

        count_stmt = select(func.count()).select_from(base.subquery())
        total: int = (await self.session.exec(count_stmt)).one()

        offset = (page - 1) * page_size
        data_stmt = self._with_relations(
            base.order_by(
                desc(Article.create_at), desc(Article.id)
            ).offset(offset).limit(page_size)
        )
        result = await self.session.exec(data_stmt)
        return list(result.all()), total

    async def _resolve_categories(self, category_ids: List[int]) -> List[Category]:
        if not category_ids:
            return []
        categories = (await self.session.exec(
            select(Category).where(
                Category.id.in_(category_ids),  # type: ignore
            )
        )).all()
        if len(categories) != len(set(category_ids)):
            raise ServiceError("存在无效的分类")
        for category in categories:
            if category.parent_id == 0:
                raise ServiceError("文章仅支持关联二级分类")
        return list(categories)

    async def create(
        self,
        *,
        title: str,
        content: Optional[str],
        cover_img_slug: Optional[str],
        is_recommended: bool,
        user_id: int,
        category_ids: List[int],
        create_at: Optional[datetime] = None,
    ) -> Article:
        article_kwargs: dict = dict(
            title=title,
            content=content,
            cover_img_slug=cover_img_slug,
            is_recommended=is_recommended,
            user_id=user_id,
        )
        # 超管指定发布时间；否则走模型 default_factory
        if create_at is not None:
            article_kwargs["create_at"] = create_at
        article = Article(**article_kwargs)  # type: ignore[arg-type]
        article.categories = await self._resolve_categories(category_ids)
        self.session.add(article)
        await self.session.flush()
        return article

    async def update(self, slug: str, **fields) -> Optional[Article]:
        article = await self.get_by_slug(slug)
        if article is None:
            return None
        # 显式传 null 视为清空全部分类；先解析、最终统一赋值
        has_categories = "category_ids" in fields
        new_categories = await self._resolve_categories(
            fields.pop("category_ids") or []
        ) if has_categories else []
        # 先校验后赋值，避免中途抛错留下脏对象
        for key, value in fields.items():
            if value is None and key not in self.NULLABLE_FIELDS:
                raise ServiceError(f"字段 {key} 不能为空")
        for key, value in fields.items():
            setattr(article, key, value)
        if has_categories:
            article.categories = new_categories
        await self.session.flush()
        return article

    async def batch_apply_category(
        self, slugs: List[str], category_id: int, mode: Literal["add", "remove"]
    ) -> int:
        """批量加入/移出一个二级分类（幂等：add 补缺失关联，remove 直接删关联）。
        任一 slug 不存在或已删除 → ServiceError（先校验后变更，整批不生效）。
        直接操作关联表，避免批量场景加载 ORM 关联集合。"""
        unique_slugs = list(dict.fromkeys(slugs))
        await self._resolve_categories([category_id])  # 校验（一级/不存在 → ServiceError）
        rows = (await self.session.exec(
            select(Article.id).where(
                Article.slug.in_(unique_slugs),
                Article.is_deleted == False,  # noqa: E712
            )
        )).all()
        article_ids = [int(r) for r in rows]
        if len(article_ids) != len(unique_slugs):
            slugs_found = [r[1] for r in (await self.session.exec(
                select(Article.id, Article.slug).where(Article.slug.in_(unique_slugs))
            )).all()]
            missing = sorted(set(unique_slugs) - set(slugs_found))
            raise ServiceError(f"文章不存在或已删除: {', '.join(missing)}")
        if mode == "add":
            linked = {int(r) for r in (await self.session.exec(
                select(ArticleCategory.article_id).where(
                    ArticleCategory.article_id.in_(article_ids),
                    ArticleCategory.category_id == category_id,
                )
            )).all()}
            to_insert = [
                {"article_id": aid, "category_id": category_id}
                for aid in article_ids if aid not in linked
            ]
            if to_insert:
                await self.session.exec(sa_insert(ArticleCategory), params=to_insert)
        else:
            await self.session.exec(
                sa_delete(ArticleCategory).where(
                    ArticleCategory.article_id.in_(article_ids),
                    ArticleCategory.category_id == category_id,
                )
            )
        await self.session.flush()
        return len(article_ids)

    async def increment_like(self, slug: str) -> Optional[int]:
        """匿名点赞：原子自增并返回最新计数（UPDATE ... RETURNING 单次往返）；
        文章不存在（或已删除）返回 None"""
        result = await self.session.exec(
            update(Article)
            .where(Article.slug == slug, Article.is_deleted == False)  # noqa: E712
            .values(like_count=Article.like_count + 1)
            .returning(Article.like_count)
        )
        row = result.first()
        return int(row[0]) if row is not None else None

    async def increment_view(self, slug: str) -> Optional[int]:
        """浏览量：原子自增并返回最新计数（UPDATE ... RETURNING 单次往返）；
        文章不存在（或已删除）返回 None"""
        result = await self.session.exec(
            update(Article)
            .where(Article.slug == slug, Article.is_deleted == False)  # noqa: E712
            .values(view_count=Article.view_count + 1)
            .returning(Article.view_count)
        )
        row = result.first()
        return int(row[0]) if row is not None else None

    async def soft_delete(self, slug: str) -> bool:
        article = await self.get_by_slug(slug)
        if article is None:
            return False
        article.is_deleted = True
        await self.session.flush()
        return True

    async def restore(self, slug: str) -> Optional[Article]:
        """恢复软删除文章（幂等：未删除时直接返回原文章）；不存在返回 None"""
        article = await self.get_by_slug(slug, include_deleted=True)
        if article is None:
            return None
        if article.is_deleted:
            article.is_deleted = False
            await self.session.flush()
        return article

    async def count_daily(
        self,
        start_at: date,
        end_at: date,
        user_id: Optional[int] = None,
    ) -> dict[date, int]:
        """按天统计 [start_at, end_at] 内发布的未删除文章数，返回 {date: count}。

        两端均为自然日且包含当天；只返回有数据的天，补零由 service 负责。
        """
        day = func.date(Article.create_at)
        stmt = select(day, func.count()).where(
            Article.is_deleted == False,  # noqa: E712
            Article.create_at >= datetime.combine(start_at, datetime.min.time()),
            Article.create_at < datetime.combine(end_at + timedelta(days=1), datetime.min.time()),
        )
        if user_id is not None:
            stmt = stmt.where(Article.user_id == user_id)
        stmt = stmt.group_by(day)
        rows = (await self.session.exec(stmt)).all()
        return {date.fromisoformat(str(d)): int(c) for d, c in rows if d is not None}

    async def count_by_category(
        self, user_id: Optional[int] = None
    ) -> list["CategoryStat"]:
        """按二级分类统计未删除文章数，返回 [(分类名, 数量)]，按数量降序、同名靠前。"""
        stmt = (
            select(Category.id, Category.name, func.count())
            .select_from(Article)
            .join(ArticleCategory, ArticleCategory.article_id == Article.id)
            .join(Category, Category.id == ArticleCategory.category_id)
            .where(
                Article.is_deleted == False,  # noqa: E712
                Category.parent_id != 0,
            )
        )
        if user_id is not None:
            stmt = stmt.where(Article.user_id == user_id)
        # 分类名允许重名：必须按 id+name 分组，否则不同父级下的同名二级分类会被合并
        stmt = stmt.group_by(Category.id, Category.name).order_by(
            func.count().desc(), Category.name, Category.id
        )
        rows = (await self.session.exec(stmt)).all()
        return [CategoryStat(str(name), int(c)) for _id, name, c in rows]

    async def count_created_between(
        self,
        start_at: datetime,
        end_at: datetime,
        user_id: Optional[int] = None,
    ) -> int:
        """统计 [start_at, end_at] 内发布的未删除文章数（按 create_at 发布时刻）。

        user_id 为 None 时统计全站（超管视角），否则只统计该作者本人。
        """
        base = select(Article).where(
            Article.is_deleted == False,  # noqa: E712
            Article.create_at >= start_at,
            Article.create_at <= end_at,
        )
        if user_id is not None:
            base = base.where(Article.user_id == user_id)
        count_stmt = select(func.count()).select_from(base.subquery())
        return int((await self.session.exec(count_stmt)).one())
