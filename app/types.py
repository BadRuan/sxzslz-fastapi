"""全局通用常量与类型别名。

将散落在 settings/service/dao/routers 中的重复文案、允许值集合、
业务规则阈值等在此集中定义，供各层复用，避免同一份字符串在多处
重复维护而导致不一致。
"""

from typing import Final, FrozenSet

# 文章列表允许的排序字段：仅这两个值，避免字符串拼写散落在各处
ARTICLE_ORDER_FIELDS: Final[FrozenSet[str]] = frozenset({"id", "create_at"})

# 文章可空字段：显式传 null 表示清空；非空字段传 null 应返回 400
ARTICLE_NULLABLE_FIELDS: Final[FrozenSet[str]] = frozenset({"content", "cover_img_slug"})

# 分类写操作 / 用户账户管理专属 403 文案（各模块引用，统一文案）
CATEGORY_MANAGE_FORBIDDEN: Final[str] = "仅超级管理员可管理文章分类"
ACCOUNT_MANAGE_FORBIDDEN: Final[str] = "仅超级管理员可管理用户账户"

# 文件（图片/文档）管理专属 403 文案
FILE_FORBIDDEN: Final[str] = "无权限操作该文件"

# 文章修改权限专属 403 文案
ARTICLE_FORBIDDEN: Final[str] = "无权修改他人文章"
ARTICLE_DELETE_FORBIDDEN: Final[str] = "无权删除他人文章"
ARTICLE_RESTORE_FORBIDDEN: Final[str] = "无权恢复他人文章"

# 默认分页参数
DEFAULT_PAGE: Final[int] = 1
DEFAULT_PAGE_SIZE: Final[int] = 20
MAX_PAGE_SIZE: Final[int] = 100

# 图片/文档列表默认页大小
FILE_DEFAULT_PAGE_SIZE: Final[int] = 30

# 泵站运行记录专属 403 文案
STATION_RECORD_FORBIDDEN: Final[str] = "无权修改他人运行记录"
STATION_RECORD_DELETE_FORBIDDEN: Final[str] = "仅超级管理员可删除泵站运行记录"

# 头像专属 403 文案（仅本人可设置/清除自己的头像，超管也不代设）
AVATAR_FORBIDDEN: Final[str] = "只能使用自己上传的图片作为头像"

# 运行记录导出单次上限（超限 400，提示缩小查询范围）
STATION_RECORD_EXPORT_MAX_ROWS: Final[int] = 10000

# 运行记录导入单次数据行上限（与导出对称；超限 400，提示分批导入）
STATION_RECORD_IMPORT_MAX_ROWS: Final[int] = 10000

# 12 个合法泵站名（顺序与前端 stationStore / 设计 §4 完全一致，全角括号不得改写）
STATION_NAMES: Final[tuple[str, ...]] = (
    "藏墩二站",
    "藏墩一站",
    "大桥泵站",
    "河南汤站",
    "黄山寺排灌站（老站）",
    "黄山寺排灌站（新站）",
    "老坝泵站",
    "童子圩泵站",
    "新坝泵站",
    "姚郭泵站",
    "雍镇泵站",
    "裕溪泵站",
)

# 运行情况枚举
RUN_STATUSES: Final[FrozenSet[str]] = frozenset({"正常", "异常", "停机"})

# 泵站运行记录列表默认页大小与页大小上限（独立常量，与文章列表分离）
STATION_RECORD_DEFAULT_PAGE_SIZE: Final[int] = 20
STATION_RECORD_MAX_PAGE_SIZE: Final[int] = 50
