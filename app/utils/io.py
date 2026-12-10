import asyncio
import errno
import hashlib
from os import makedirs, remove
from os.path import exists
from typing import IO, Iterable, Optional

from fastapi import UploadFile
from starlette.requests import ClientDisconnect

DEFAULT_CHUNK_SIZE = 1024 * 1024  # 1MB


class FileTooLargeError(ValueError):
    """上传字节数超过上限；由 service 层转为 ServiceError → 400"""

    def __init__(self, limit_bytes: int) -> None:
        self.limit_bytes = limit_bytes
        super().__init__(f"文件大小超过限制（最大 {limit_bytes} 字节）")


class StorageError(ValueError):
    """落盘失败（磁盘满 / 无权限 / 其他 I/O 错误）；由 service 层转为 ServiceError → 400"""


def storage_error_from(exc: OSError) -> StorageError:
    """把底层 OSError 归类为用户可读的 StorageError（磁盘满 / 权限 / 其他）"""
    if exc.errno == errno.ENOSPC:
        return StorageError("服务器磁盘空间已满，请联系管理员清理后重试")
    if exc.errno in (errno.EACCES, errno.EPERM):
        return StorageError("服务器存储目录无写入权限，请联系管理员")
    return StorageError("文件保存到服务器失败，请稍后重试")


def _remove_quietly(filepath: str) -> None:
    """清理半成品文件；失败（已不存在等）不抛出，避免掩盖原始错误"""
    try:
        if exists(filepath):
            remove(filepath)
    except OSError:
        pass


def file_error(index: int, file: UploadFile, cause: object) -> str:
    """批量上传的逐文件错误文案：定位第几个文件、原始文件名与失败原因。

    图片与文档批量上传共用，避免两处维护同一段文案。
    """
    filename = file.filename or "未命名"
    return f"第 {index} 个文件「{filename}」：{cause}"


def ensure_dirs(dirs: Iterable[str]) -> None:
    for d in dirs:
        makedirs(d, exist_ok=True)


def write_bytes_sync(filepath: str, content: bytes) -> None:
    with open(filepath, "wb") as f:
        f.write(content)


async def write_bytes_async(filepath: str, content: bytes) -> None:
    """async 上下文里的落盘：阻塞文件写入放到线程池，不卡事件循环"""
    await asyncio.to_thread(write_bytes_sync, filepath, content)


def _md5_file_sync(filepath: str) -> str:
    """同步计算文件 MD5（1MB/块流式读取，不把整文件读进内存）。"""
    h = hashlib.md5()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(DEFAULT_CHUNK_SIZE), b""):
            h.update(chunk)
    return h.hexdigest()


async def md5_file_async(filepath: str) -> str:
    """MD5 计算的异步版：磁盘读 + 哈希放线程池，不阻塞事件循环。"""
    return await asyncio.to_thread(_md5_file_sync, filepath)


def _open_write(filepath: str) -> IO[bytes]:
    # 用模块全局名 open：既有测试通过 monkeypatch("app.utils.io.open") 模拟磁盘错误
    return open(filepath, "wb")


async def write_upload_stream(
    filepath: str,
    file: UploadFile,
    max_bytes: int | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> int:
    """分块流式落盘上传文件（边收边写，避免整文件进内存）；返回总字节数。

    文件打开与逐块写入都放线程池：慢盘不会卡事件循环，语义仍是边收边写。

    失败路径一律删除半成品：
    - 超过 max_bytes → FileTooLargeError
    - 磁盘满 / 无权限 / 写入失败 → StorageError
    - 客户端中断上传（取消/断网）→ ClientDisconnect 原样抛出（连接已断，无需响应体）
    """
    total = 0
    f: Optional[IO[bytes]] = None
    closed = False
    try:
        f = await asyncio.to_thread(_open_write, filepath)
        while True:
            chunk = await file.read(chunk_size)
            if not chunk:
                break
            total += len(chunk)
            if max_bytes is not None and total > max_bytes:
                raise FileTooLargeError(max_bytes)
            await asyncio.to_thread(f.write, chunk)
        await asyncio.to_thread(f.close)
        closed = True
    except FileTooLargeError:
        _remove_quietly(filepath)
        raise
    except ClientDisconnect:
        # 用户取消 / 断网：清理半成品，避免 uploads 残留垃圾文件
        _remove_quietly(filepath)
        raise
    except OSError as exc:
        _remove_quietly(filepath)
        raise storage_error_from(exc) from exc
    except Exception:
        # 兜底：任何未预期异常也不留半成品
        _remove_quietly(filepath)
        raise
    finally:
        # 统一关句柄（含 FileTooLargeError / ClientDisconnect / CancelledError 路径）；
        # 成功路径已显式 close 后跳过，保留 to_thread 语义
        if not closed:
            _close_quietly(f)
    return total


def _close_quietly(f: Optional[IO[bytes]]) -> None:
    """异常路径关闭已打开的文件句柄；关闭失败不掩盖原始异常。"""
    if f is None:
        return
    try:
        f.close()
    except OSError:
        pass

