from os import path, remove
from typing import Literal, Optional

from fastapi import UploadFile
from sqlmodel.ext.asyncio.session import AsyncSession

from app.dao import DocumentCrud
from app.errors import ServiceError
from app.model import Document
from app.model.document import generate_slug
from app.schema import DocumentOut, DocumentSort, PageResponse, page_response
from app.settings import (
    DOCUMENT_EXTENSIONS,
    DOCUMENT_TYPE_LABEL,
    allow_type,
    settings,
    upload_dir,
)
from app.service.file import BaseFileService
from app.service.operation_log import OperationService
from app.utils import storage_error_from


def ensure_document_type(content_type: str | None, filename: str | None = None) -> None:
    """文档类型校验（单文件 / 批量共用同一文案）

    MIME 白名单优先；浏览器 File.type 由系统 MIME 表查得、并不可靠
    （如部分国产浏览器对 doc/docx/xls/xlsx 报 application/octet-stream 或空串），
    MIME 不中时按扩展名兜底（扩展名与 Content-Type 同为客户端提供，信任级别不变）。
    """
    received = content_type or "未知"
    ext = path.splitext(filename or "")[1].lower().lstrip(".")
    if received not in allow_type.document and ext not in DOCUMENT_EXTENSIONS:
        raise ServiceError(
            f"不支持的文件类型「{received}」，仅支持 {DOCUMENT_TYPE_LABEL} 格式"
        )


class DocumentService(BaseFileService[Document]):
    POINT_KIND: Literal["image", "document"] = "document"
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        super().__init__(
            DocumentCrud(session),
            slug_factory=generate_slug,
            max_bytes=settings.MAX_DOCUMENT_SIZE_MB * 1024 * 1024,
            size_limit_msg=f"文件大小超过限制（最大 {settings.MAX_DOCUMENT_SIZE_MB}MB）",
            dirs=(upload_dir.document,),
        )

    def ensure_type(self, content_type: str | None, filename: str | None = None) -> None:
        ensure_document_type(content_type, filename)

    async def list_paginated(
        self,
        page: int,
        page_size: int,
        sort: DocumentSort = DocumentSort.uploaded_at,
        user_id: Optional[int] = None,
    ) -> PageResponse[DocumentOut]:
        items, total = await self.crud.list_paginated(
            page, page_size, order_by_field=sort.value, user_id=user_id
        )
        return page_response(
            [DocumentOut.model_validate(i) for i in items], total, page, page_size
        )

    async def add(
        self,
        filename: str,
        mime_type: str,
        file: UploadFile,
        user_id: int,
        *,
        operator_id: Optional[int] = None,
        operator_name: Optional[str] = None,
        client_ip: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Optional[Document]:
        try:
            result = await super().add(filename, mime_type, file, user_id)
        except ServiceError as exc:
            await OperationService(self.session).log_operation(
                action="upload_document",
                object_type="document",
                object_id=filename,
                object_name=filename,
                operator_id=operator_id,
                operator_name=operator_name,
                result="failed",
                message=str(exc),
                client_ip=client_ip,
                user_agent=user_agent,
            )
            raise
        if result is None:
            await OperationService(self.session).log_operation(
                action="upload_document",
                object_type="document",
                object_id=filename,
                object_name=filename,
                operator_id=operator_id,
                operator_name=operator_name,
                result="failed",
                message="上传失败",
                client_ip=client_ip,
                user_agent=user_agent,
            )
            return None
        await OperationService(self.session).log_operation(
            action="upload_document",
            object_type="document",
            object_id=result.slug,
            object_name=result.raw_filename,
            operator_id=operator_id,
            operator_name=operator_name,
            result="success",
            client_ip=client_ip,
            user_agent=user_agent,
        )
        return result

    async def add_many(self, files: list[UploadFile], user_id: int) -> list[Document]:
        return await super().add_many(files, user_id)

    async def find_by_slug(self, slugname: str) -> Optional[Document]:
        """只读查询，不自增 view（权限校验 / 改名前定位用）"""
        return await self.crud.get_by_slug(slugname)

    async def remove(
        self,
        slugname: str,
        *,
        operator_id: Optional[int] = None,
        operator_name: Optional[str] = None,
        client_ip: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> bool:
        """删除 DB 记录并清理磁盘文件；记录不存在返回 False"""
        existing = await self.crud.get_by_slug(slugname)
        object_name = existing.raw_filename if existing else None
        result = await self._remove(slugname)
        await OperationService(self.session).log_operation(
            action="delete_document",
            object_type="document",
            object_id=slugname,
            object_name=object_name,
            operator_id=operator_id,
            operator_name=operator_name,
            result="success" if result else "failed",
            message=None if result else "文档不存在",
            client_ip=client_ip,
            user_agent=user_agent,
        )
        return result

    async def rename(
        self,
        slugname: str,
        raw_filename: str,
        *,
        operator_id: Optional[int] = None,
        operator_name: Optional[str] = None,
        client_ip: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Optional[Document]:
        """改展示名；记录不存在返回 None"""
        existing = await self.crud.get_by_slug(slugname)
        if existing is None:
            await OperationService(self.session).log_operation(
                action="update_document_name",
                object_type="document",
                object_id=slugname,
                object_name=None,
                operator_id=operator_id,
                operator_name=operator_name,
                result="failed",
                message="文档不存在",
                client_ip=client_ip,
                user_agent=user_agent,
            )
            return None
        updated = await self.crud.update_raw_filename(slugname, raw_filename)
        await OperationService(self.session).log_operation(
            action="update_document_name",
            object_type="document",
            object_id=slugname,
            object_name=raw_filename,
            operator_id=operator_id,
            operator_name=operator_name,
            result="success",
            client_ip=client_ip,
            user_agent=user_agent,
        )
        return updated

    async def get_by_slug(self, slugname: str) -> Optional[Document]:
        document: Optional[Document] = await self.crud.get_by_slug(slugname)
        if document is None:
            return None
        # 原子自增并用 RETURNING 的新计数就地更新，省掉一次 refresh 查询
        new_view = await self.crud.record_view(slugname)
        if new_view is not None:
            document.view = new_view
        return document
