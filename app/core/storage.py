"""磁盘与上传目录统计（router 与 service 共用）。

放在 core 而不是 router：/base/storage 与 /admin/dashboard 都要用，
service 不能反向依赖 router。
"""

import asyncio
import os
import shutil
from pathlib import Path


def existing_dir(path: Path) -> Path:
    """向上回溯到最近的已存在目录：上传目录首次部署时可能还未创建"""
    current = path
    while not current.exists() and current != current.parent:
        current = current.parent
    return current


def dir_size(root: Path) -> int | None:
    """递归统计目录占用（字节）；目录缺失返回 0；遍历遇 OSError 返回 None"""
    if not root.is_dir():
        return 0
    total = 0
    try:
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                file_path = Path(dirpath, name)
                try:
                    total += file_path.stat().st_size
                except OSError:  # 单个文件被占用/无权限不影响整体统计
                    continue
    except OSError:
        return None
    return total


async def disk_stats(root: Path) -> tuple[int, int, int, float, int | None]:
    """返回 (total, used, free, usage_percent, uploads_bytes)；磁盘不可读抛 OSError/ValueError"""
    stat_target = await asyncio.to_thread(existing_dir, root)
    usage = await asyncio.to_thread(shutil.disk_usage, stat_target)
    percent = round(usage.used / usage.total * 100, 1) if usage.total else 0.0
    return usage.total, usage.used, usage.free, percent, await asyncio.to_thread(dir_size, root)
