# 前端对接文档

> 本文档面向前端开发，覆盖鉴权、错误处理、全部接口与真实响应示例。示例响应均由当前版本 API 实测采集。
>
> 服务端交互契约以本文为准；字段命名与状态码如有疑问，可对照项目 `README.md` 的数据模型章节或在线 ` docs `（FastAPI 自带 `/docs` Swagger 页面，开发环境直接访问）。

---

## 目录

1. [环境与全局约定](#1-环境与全局约定)
2. [鉴权流程](#2-鉴权流程)
3. [统一错误处理](#3-统一错误处理)
4. [分页约定](#4-分页约定)
5. [基础信息 `/base/`](#5-基础信息-base)
6. [分类模块 `/categories`](#6-分类模块-categories)
7. [文章模块 `/articles`](#7-文章模块-articles)
8. [图片模块 `/image`](#8-图片模块-image)
9. [文件模块 `/document`](#9-文件模块-document)
10. [操作日志模块 `/logs`](#10-操作日志模块-logs)
11. [积分模块 `/points`](#11-积分模块-points)
12. [泵站运行记录 `/station-records`](#12-泵站运行记录-station-records)
13. [通用数据结构](#13-通用数据结构)
14. [常见问题 FAQ](#14-常见问题-faq)
15. [账户头像与运行记录 Excel 导入导出](#15-账户头像与运行记录-excel-导入导出)

---

## 1. 环境与全局约定

| 约定 | 说明 |
|------|------|
| 开发地址 | `http://127.0.0.1:8000`（`uv run fastapi dev`） |
| 生产地址 | `http://<host>:8088`（Docker / `python main.py`） |
| 路径尾斜杠 | 集合路径**必须带尾斜杠**：`/articles/`、`/categories/`、`/image/`、`/document/`、`/base/`。不带会返回 `307`，部分客户端对 `307` + POST 请求体处理不一致 |
| 请求编码 | JSON 接口：`Content-Type: application/json`；上传接口：`multipart/form-data`。单文件上传字段名**固定为 `file`**；批量上传字段名**固定为 `files`**（同一字段名重复出现） |
| 时间格式 | `create_at` / `uploaded_at` 为 ISO 8601 **本地时间、无时区后缀**，如 `2026-10-27T13:01:37.520947`，按服务器时区（`Asia/Shanghai`）解析 |
| 跨域 | 前端源必须包含在服务端环境变量 `CORS_ORIGINS`（逗号分隔），否则浏览器拦截 |
| 上传大小 | 服务端强制限制：图片默认 ≤ 30MB（`MAX_IMAGE_SIZE_MB`）、文档默认 ≤ 50MB（`MAX_DOCUMENT_SIZE_MB`）；超限返回 `400`。前端仍建议用 `file.size` 预检，避免白传 |
| 在线调试 | 开发环境访问 `/docs`（Swagger UI）可交互调试全部接口 |

### 鉴权总览

- **角色**：`is_superuser=true` 为**超级管理员**（默认账号 `ruanfumin`），其余均为普通用户。登录后从 `/auth/me` 或 `/base/` 的 `user[].is_superuser` 判断。
- **公开 GET**：文章列表/详情/搜索、图片本体 `GET /image/{slug}`、分类、`/base/`。
- **需登录 GET**：图片列表 `GET /image/`、文件列表 `GET /document/`、文件下载 `GET /document/{slug}`、操作日志 `GET /logs/`（超管查全量；普通用户固定只看**本人**日志）。
- **写操作需登录**：分类/文章的 `POST` / `PATCH` / `DELETE`、图片/文件的 `POST` 上传、文件/图片的 `PATCH` / `DELETE`、修改密码；其中**分类管理、批量分类与用户账户管理（`/users`）仅超管**（普通用户 → 403）。
- **权限边界（摘要）**：
  - 文章列表：**匿名** = 公开全量（前台）；**普通用户** = 固定只返回**自己**的文章（`user_id` 参数被忽略）；**超管** = 全量（可按 `user_id` 过滤、`is_deleted=true` 查回收站）。带非法/过期 token → `401`（不降级为匿名）。
  - 文章搜索：**始终公开全量**（仅未删文章），不随调用者收敛；该接口不解析鉴权，携带 token（含非法/过期 token）也不影响结果、不会 401。
  - 文章：普通用户只能改/删/恢复**自己**的；超管可改任意，并可指定 `user_id`（作者）与 `create_at`（发布时间）。`view_count` / `like_count` 对所有人均不可 PATCH。
  - 分类：`GET` 保持公开；**创建/修改/删除分类与批量分类仅超管**，普通用户 → `403 仅超级管理员可管理文章分类`。
  - 用户账户：超管可**创建普通账户**（密码缺省 `abc123`）、**停用/启用普通账户**、**重置普通账户密码为 `abc123`**；超级管理员账户受保护。
  - 图片/文档列表：普通用户只见**自己上传的**；超管见全部。
  - 操作日志 `GET /logs/`：**超管** = 全量（可按 `operator_id` 过滤）；**普通用户** = 固定只返回**本人**的操作日志（`operator_id` 参数被忽略）。
  - 文档下载：公开（无需登录）；改名/删除需本人或超管；图片本体公开（文章封面依赖）。
  - 文档/图片改名与删除：本人或超管。
- 匿名例外：`POST /articles/{slug}/like`（点赞）无需 token。

---

## 2. 鉴权流程

### 2.1 登录

```http
POST /auth/login
Content-Type: application/json

{"username": "admin", "password": "******"}
```

**成功** `200`：

```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.xxxxx.xxxxx",
  "token_type": "bearer"
}
```

**失败** `401`：

```json
{"detail": "用户名或密码错误"}
```

> 登录失败（密码错误 / 用户不存在）统一返回该文案，不区分原因。

**前端处理**：把 `access_token` 存入 localStorage（或 pinia / cookie），后续所有写请求带上：

```http
Authorization: Bearer <access_token>
```

```js
// fetch 示例
const res = await fetch(`${BASE}/articles/`, {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    Authorization: `Bearer ${localStorage.getItem("token")}`,
  },
  body: JSON.stringify({ title: "新文章" }),
});
```

### 2.2 获取当前用户

```http
GET /auth/me
Authorization: Bearer <token>
```

**成功** `200`：

```json
{
  "id": 1,
  "slug": "5ab74e52a00a",
  "nickname": "管理员"
}
```

> 不返回 `username` 和密码。`id` 与文章/文件的 `user_id` 对应。

**失败**：`401` 未提供认证凭据 / 无效或过期的令牌 / 用户不存在。

### 2.3 修改密码

```http
PUT /auth/password
Authorization: Bearer <token>
Content-Type: application/json

{"old_password": "当前密码", "new_password": "新密码（至少 6 位）"}
```

**成功** `200`：

```json
{"detail": "密码修改成功"}
```

**失败**：

| 状态码 | detail | 场景 |
|--------|--------|------|
| 400 | `原密码错误` | 旧密码不匹配 |
| 401 | `未提供认证凭据` 等 | 未登录 / token 无效 |
| 422 | detail 数组 | `new_password` 不足 6 位或缺字段 |

> 修改成功后，已签发的旧 token 在过期前仍然有效；建议引导用户用新密码重新登录。

### 2.4 前端 401 统一处理建议

```js
// 拦截器伪代码（axios 为例）
if (response.status === 401) {
  localStorage.removeItem("token");
  router.push("/login");
  // 注意：登录接口本身的 401（密码错误）不要跳转，直接展示 detail
}
```

token 过期时间为服务端配置（默认 12 小时），过期后写接口返回 `401 {"detail": "无效或过期的令牌"}`。

### 2.5 用户账户管理（仅超管）

> 仅超级管理员可调用；普通用户 → `403 仅超级管理员可管理用户账户`。无注册接口，普通账户统一由超管创建。

**创建普通账户** `POST /users/`：

```json
{"username": "zhangsan", "nickname": "张三", "password": "abc123"}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| username | string | ✓ | 登录名，唯一 |
| nickname | string | ✓ | 展示名，唯一 |
| password | string | ✗ | 至少 6 位；缺省 `abc123` |

成功 `201`：`UserOut`（`{"id", "slug", "nickname", "is_superuser": false}`）。`is_superuser` 不可通过该接口设置。

失败：`400 用户名已存在` / `400 昵称已存在`；`403` 非超管；`422` 字段缺失或密码不足 6 位。

**重置普通账户密码** `POST /users/{id}/reset-password`：

成功 `200`：`{"detail": "密码已重置为 abc123"}`（`DEFAULT_USER_PASSWORD`），重置后旧密码立即失效。

失败：`403 不能重置超级管理员密码`（目标为超管）；`404 用户不存在`；`403` 非超管。

**停用 / 启用普通账户** `PATCH /users/{id}/status`：

```json
{"is_active": false}
```

`is_active=false` 即停用：该账户**不能登录**（`403 账号已停用`），已签发的 token 在下次请求时被鉴权层拒绝（`401 账号已停用`）；`is_active=true` 恢复登录。

> 停用**不删除数据**：账户行保留，其已发布的**文章**、已上传的**图片/文档**与作者关联都保持不变，前台仍可正常访问内容。账户也没有物理删除接口。

成功 `200`：`{"id": 3, "is_active": false}`；失败：`403 不能停用超级管理员账户`（目标为超管）；`404 用户不存在`；`403` 非超管；`422` 缺少 `is_active`。

---

## 3. 统一错误处理

**所有接口的错误响应都是 JSON**，通过 `detail` 字段给出原因：

| 状态码 | 含义 | detail 类型 |
|--------|------|-------------|
| 400 | 业务校验失败 | **字符串**，可直接 toast |
| 401 | 未认证 / token 无效或过期 | **字符串**（带 `WWW-Authenticate: Bearer` 响应头） |
| 403 | 已登录但无权操作（改他人文章/文件等） | **字符串** |
| 404 | 资源不存在 | **字符串** |
| 422 | 请求参数格式非法 | **数组**，取 `detail[0].msg` 展示 |
| 500 | 服务器内部未预期异常 | **字符串**（固定 `服务器内部错误`） |

**422 响应示例**（创建文章缺 `title`）：

```json
{
  "detail": [
    {
      "type": "missing",
      "loc": ["body", "title"],
      "msg": "Field required",
      "input": {}
    }
  ]
}
```

**统一解析函数建议**：

```js
function showError(res) {
  const detail = res.detail;
  if (typeof detail === "string") return detail;           // 400/401/404/500
  if (Array.isArray(detail)) return detail[0]?.msg;        // 422
  return "请求失败";
}
```

### 401 的 detail 取值

| detail | 场景 |
|--------|------|
| `未提供认证凭据` | 缺少 `Authorization` 头 |
| `无效或过期的令牌` | token 被篡改或已过期 |
| `用户不存在` | token 合法但对应用户已被删除 |
| `账号已停用` | token 合法但账户已被停用（`is_active=false`），停用前的旧 token 同样被拒 |

### 403 的 detail 取值（权限）

| detail | 场景 |
|--------|------|
| `无权指定其他用户发布` | 普通用户创建文章时传他人的 `user_id` |
| `仅超级管理员可管理文章分类` | 普通用户创建/修改/删除分类，或调用批量分类 |
| `仅超级管理员可管理用户账户` | 普通用户创建/停用账户或重置密码 |
| `不能停用超级管理员账户` | 停用目标账户是超管 |
| `仅超级管理员可调整积分` | 普通用户调用 `POST /points/adjust` |
| `不能重置超级管理员密码` | 重置密码目标账户是超管 |
| `无权修改他人文章` | PATCH 非自己且非超管的文章 |
| `无权删除他人文章` / `无权恢复他人文章` | DELETE / restore 同上 |
| `无权限操作该文件` | 图片/文档改名或删除非本人且非超管 |
| `无权限查看该文件` | 下载他人文档 |
| `无权修改他人运行记录` | PATCH 非本人且非超管的运行记录 |
| `仅超级管理员可删除泵站运行记录` | 普通账号 DELETE 运行记录 |

### 常见 400 业务错误文案

| detail | 触发场景 |
|--------|----------|
| `用户名或密码错误` | 登录失败 |
| `原密码错误` | 修改密码时旧密码不匹配 |
| `父分类不存在` | `parent_id` 指向的分类不存在 |
| `仅支持二级分类，不能创建三级分类` | 在二级分类下再挂子分类 |
| `一级分类不支持调整父级` | PATCH 给一级分类改 `parent_id` |
| `仅支持二级分类，不能调整为一级分类` | PATCH 传 `parent_id=0` |
| `父分类必须是一级分类` | 新父级本身是二级分类 |
| `存在无效的分类` | `category_ids` 含不存在的分类 id |
| `文章仅支持关联二级分类` | `category_ids` 含一级分类 id |
| `字段 title 不能为空` | PATCH 非空字段显式传 `null`（字段名随实际而变） |
| `文章不存在或已删除: xxx` | 批量分类时 slug 不存在（整批不生效） |
| `无效的游标` | 无限滚动接口 `cursor` 格式非法（无法解析或缺键） |
| `用户名已存在` / `昵称已存在` | 创建账户时重名 |
| `不支持的图片类型「{实际Content-Type}」，仅支持 JPG、PNG、GIF、WebP、BMP、TIFF、ICO 格式` | 图片 `Content-Type` 不在白名单（`{}` 内为服务端实际收到的 MIME，为空显示 `未知`） |
| `不支持的文件类型「{实际Content-Type}」，仅支持 txt、csv、md、rtf、pdf、doc、docx、docm、xls、xlsx、xlsm、ppt、pptx、pptm、odt、ods、odp、zip、7z、rar、gz、tar、epub 格式` | 文档 `Content-Type` 不在白名单 |
| `图片大小超过限制（最大 30MB）` | 图片超过 `MAX_IMAGE_SIZE_MB` |
| `文件大小超过限制（最大 50MB）` | 文档超过 `MAX_DOCUMENT_SIZE_MB` |
| `文件内容为空` | 上传 0 字节文件 |
| `不是有效的图片文件（内容可能已损坏或格式不符）` | MIME 合法但内容无法被解码（伪图片 / 文件损坏） |
| `服务器磁盘空间已满，请联系管理员清理后重试` | 服务器磁盘写满（`ENOSPC`） |
| `服务器存储目录无写入权限，请联系管理员` | 上传目录无写权限（`EACCES` / `EPERM`） |
| `文件保存到服务器失败，请稍后重试` | 其他落盘 I/O 错误 |
| `图片处理失败，请更换图片后重试` | 生成 WebP 预览图时发生未预期错误 |
| `无权限操作该文件` | PATCH / DELETE 非上传者本人（403） |
| `无效的泵站名称` | 运行记录 `station_name` 不在 12 站内 |
| `结束时间必须晚于开始时间` | 运行记录 `ended_at <= started_at` |
| `运行记录必填字段不能为空` | PATCH 运行记录时把必填字段置 null |
| `无效的运行情况` | 运行记录 `run_status` 不在 正常/异常/停机 |

### 404 的 detail 取值

`分类不存在`、`文章不存在`、`Image not found`、`Document not found`、`用户不存在`、`运行记录不存在`。

---

## 4. 分页约定

分页有两套，按页面形态选用：

- **无限滚动**（文章列表、查看用户文章）：走 `GET /articles/infinite` 游标翻页，见 [7. 文章模块](#7-文章模块-articles)；
- **传统分页**（搜索结果、后台管理列表、回收站、图片/文档/日志列表）：走下面的 `page`/`page_size` 偏移分页。

传统分页所有列表接口统一：

**查询参数**：`page`（默认 1，≥1）、`page_size`（图片/文件默认 30，文章默认 20，范围 1~100）。

**响应结构**：

```json
{
  "data": [],
  "total": 265,
  "page": 1,
  "page_size": 20,
  "has_next": true,
  "total_pages": 14
}
```

> `page` 超出范围时 `data` 为空数组，不报错。`has_next = page * page_size < total`。`total_pages = ceil(total / page_size)`（`total=0` 时为 0）。

**翻页条约定**（首页 / 上一页 / 下一页 / 尾页直接跳转，典型用于搜索结果页）：

| 按钮 | 请求参数 | 边界处理 |
|---|---|---|
| 首页 | `page=1` | 恒可用 |
| 上一页 | `page=max(1, page-1)` | `page=1` 时禁用 |
| 下一页 | `page=page+1` | 仅 `has_next=true` 时可用 |
| 尾页 | `page=total_pages` | `total_pages=0`（无结果）时禁用 |

跳转后以响应里的 `page` 为准刷新当前页码；`total_pages` 直接取自响应，无需前端自行推导。

---

## 5. 基础信息 `/base/`

### GET `/base/`

公开。一次拿到导航所需数据：**分类树**（一级 → 二级）+ **用户列表**。分类树按 `sort, id` 升序。

**响应** `200`：

```json
{
  "category": [
    {
      "id": 1,
      "name": "财务信息",
      "sort": 0,
      "children": [
        {
          "id": 2,
          "name": "泵站托管",
          "sort": 0,
          "children": []
        }
      ]
    },
    {
      "id": 3,
      "name": "单位概况",
      "sort": 1,
      "children": []
    }
  ],
  "user": [
    {
      "id": 1,
      "slug": "5ab74e52a00a",
      "nickname": "管理员"
    }
  ]
}
```

> 分类严格二级：一级分类的 `children` 挂二级分类，二级分类 `children` 恒为 `[]`。文章只挂**二级分类**。

---

### GET `/base/storage`（需登录）

服务器磁盘容量与 `uploads/` 目录占用，供后台「站点容量」展示。

**响应** `200`：`StorageOut`：

| 字段 | 类型 | 说明 |
|------|------|------|
| total | int | 磁盘总容量（字节） |
| used | int | 已用（字节） |
| free | int | 剩余（字节） |
| usage_percent | float | 使用率（百分数） |
| uploads_bytes | int | `uploads/` 目录占用（字节） |

```json
{ "total": 499470094336, "used": 408628961280, "free": 90841133056, "usage_percent": 81.8, "uploads_bytes": 123456789 }
```

**失败**：
- `401`：未登录。
- `500 {"detail": "无法读取磁盘容量信息"}`：磁盘信息不可读。

---

## 6. 分类模块 `/categories`

> `parent_id=0` 是一级分类（仅展示分组），否则为二级分类（挂文章）。名称**允许重名**。

### GET `/categories/`

公开。扁平列表（一级、二级混在同一数组，按 `parent_id` 自行组树），按 `sort, id` 升序。

**响应** `200`：

```json
[
  {"id": 1, "name": "财务信息", "parent_id": 0, "sort": 0},
  {"id": 2, "name": "泵站托管", "parent_id": 1, "sort": 0},
  {"id": 3, "name": "单位概况", "parent_id": 0, "sort": 1}
]
```

### POST `/categories/`（仅超管）

**请求体**：

```json
{"name": "招标采购", "parent_id": 0, "sort": 2}
```

| 字段 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| name | string | ✓ | — | 分类名称（允许重名） |
| parent_id | int | ✗ | 0 | `0` = 一级分类；否则必须指向一个一级分类 |
| sort | int | ✗ | 0 | 越小越靠前（同级之间） |

**成功** `201`：

```json
{"id": 4, "name": "招标采购", "parent_id": 0, "sort": 2}
```

**失败**：`403 仅超级管理员可管理文章分类`（普通用户）；`400` 父分类不存在 / 尝试创建三级分类。

### GET `/categories/{id}`（公开）

**成功** `200`：

```json
{"id": 2, "name": "泵站托管", "parent_id": 1, "sort": 0}
```

**失败**：`404 分类不存在`。

### PATCH `/categories/{id}`（仅超管）

只更新传入字段：

```json
{"name": "财务公开", "sort": 10}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| name | string | 分类名称 |
| parent_id | int | 二级分类可改挂到另一个一级分类下；一级分类不可调父级、不能传 `0` |
| sort | int | 排序值 |

**成功** `200`：`CategoryOut`。**失败**：`403 仅超级管理员可管理文章分类`（普通用户）；`400` 父级调整非法；`404` 不存在。

### DELETE `/categories/{id}`（仅超管）

硬删除，**级联删除其子分类**，并清理文章的分类关联（文章本体保留）。

**成功** `204` 空 body；**失败** `403 仅超级管理员可管理文章分类`（普通用户）；`404`。

---

## 7. 文章模块 `/articles`

> 文章一律以 **slug** 定位（创建时自动生成的 16 位 hex），**不支持按数字 id 操作**。

### GET `/articles/`

分页列表（传统分页）。**用途：后台管理列表、回收站、按标题定位编辑**——前台文章列表与查看用户文章统一走无限滚动 [`GET /articles/infinite`](#get-articlesinfinite)。

**默认排序**：带 `user_id` 过滤（查看用户文章）时按 `create_at` 发布时间倒序（最新发布在前）；否则按调用者区分——匿名（前台新闻列表）按 `create_at` 发布时间倒序；登录态（后台管理）按 `id` 发布 id 倒序（最新创建在前）。任何情况都可用 `sort` 显式选择。

**可见范围**（按调用者身份收敛）：

| 调用者 | 返回范围 |
|--------|----------|
| 匿名（无 `Authorization` 头） | 公开全量（前台列表） |
| 普通用户（带 token） | **固定只返回自己**的文章，`user_id` 参数被忽略；`is_deleted=true` 同样只枚举自己的回收站 |
| 超管（带 token） | 全量，`user_id` 过滤、`is_deleted` 回收站、`sort` 排序均照常使用 |

> 带非法/过期 token → `401`（不静默降级为匿名，避免权限收敛被绕过）。

**查询参数**：

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| page | int | 1 | 页码 |
| page_size | int | 20 | 每页条数（1~100） |
| category_id | int | 无 | 按**二级分类** id 精确过滤（不聚合一级分类下的子分类） |
| user_id | int | 无 | 按作者过滤（**仅超管生效**；普通用户被强制收敛为本人） |
| sort | `create_at` \| `id` | 按场景 | 排序字段（均倒序）：`create_at`=发布时间；`id`=发布 id。不传时：带 `user_id` 过滤（查看用户文章）默认 `create_at`；否则匿名默认 `create_at`、登录（后台管理）默认 `id` |
| is_deleted | bool | false | `false` 正常列表；`true` 回收站（后台用） |
| keyword | string | 无 | 按**标题**模糊搜索（1~50 字；空格分隔多词 **AND**；大小写不敏感，`%`/`_` 按字面量）。后台管理用它定位文章后走 `PATCH /articles/{slug}` 编辑；仅在上述可见范围内过滤；纯空白或超 50 字 → `422` |

示例：`GET /articles/?page=1&page_size=20&category_id=2`；后台按标题定位：`GET /articles/?keyword=泵站&sort=id`

> 后台管理列表默认 id 倒序；需要按日期排序时显式传 `sort=create_at`。前台新闻列表默认发布时间倒序，需要按创建顺序时传 `sort=id`。带 `user_id` 过滤（查看用户文章）默认发布时间倒序，与无限滚动接口一致。`create_at` 相同时按 `id` 倒序兜底，翻页顺序稳定。

**响应** `200`（列表**不含 `content`**）：

```json
{
  "data": [
    {
      "id": 1,
      "slug": "bee38b58a04d4e68",
      "cover_img_slug": "0bee5133169c4e888c147aba8864fa14.png",
      "title": "2026年支出预算表公示",
      "is_deleted": false,
      "is_recommended": true,
      "create_at": "2026-10-27T13:01:37.520947",
      "view_count": 0,
      "like_count": 0,
      "categories": [
        {"id": 2, "name": "泵站托管", "sort": 0, "children": []}
      ],
      "user": {
        "id": 1,
        "slug": "5ab74e52a00a",
        "nickname": "管理员"
      }
    }
  ],
  "total": 2,
  "page": 1,
  "page_size": 20,
  "has_next": false,
  "total_pages": 1
}
```

> 可见性由服务端统一过滤：前台永远拿不到已删文章；后台回收站传 `is_deleted=true`。
>
> **后台按标题定位编辑**：`GET /articles/?keyword=泵站&sort=id` 用 `keyword` 按标题模糊搜索（只匹配标题、多词 AND，可与 `user_id` / `category_id` / `is_deleted` 组合），取返回项的 `slug` 后走 `PATCH /articles/{slug}` 编辑。

### GET `/articles/search`

公开搜索标题与正文，支持多关键词（空格分隔，**AND**：每个词都要命中）。结果**统一按发布时间倒序**（`create_at`、`id` 均倒序），不按相关度或命中字段加权；仅返回未删除文章，且**始终为公开全量**（不因 token 收敛为本人文章）。

**分页方式：传统分页**（非无限滚动）。搜索结果页配翻页条（首页 / 上一页 / 下一页 / 尾页直接跳转），按 [4. 分页约定](#4-分页约定) 的翻页条表格实现：首页 `page=1`、上一页 `page=max(1, page-1)`、下一页 `page=page+1`（`has_next=true` 时可用）、尾页 `page=total_pages`（直接取响应里的 `total_pages`）。

**查询参数**：

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| keyword | string | — | 必填，1~50 字；空格分隔多个词（AND）；`%` / `_` 按字面量匹配 |
| scope | `all` \| `title` \| `content` | `all` | 搜索范围：标题+正文 / 仅标题 / 仅正文 |
| page | int | 1 | 页码 |
| page_size | int | 20 | 每页条数（1~100） |
| category_id | int | 无 | 按**二级分类** id 精确过滤 |

示例：`GET /articles/search?keyword=泵站%20托管&scope=content&page=1&page_size=20`

**响应** `200`：`ArticleSearchPageOut`（= `PageResponse[ArticleSearchOut]` + `elapsed_ms` 耗时毫秒）。`ArticleSearchOut` 继承 `ArticleOut`，额外返回：

| 字段 | 类型 | 说明 |
|------|------|------|
| content_snippet | string \| null | 正文命中片段（纯文本，已剥 HTML 标签；首尾 `…` 表示截断）；仅标题命中或 `scope=title` 时为 `null` |
| matched_terms | string[] | 后端拆分并去重后的关键词，供前端高亮 |
| matched_fields | string[] | 实际命中字段：`["title"]`、`["content"]` 或两者 |

```json
{
  "data": [
    {
      "id": 265,
      "slug": "f46bd9b7776c42e4",
      "cover_img_slug": null,
      "title": "泵站托管服务公告",
      "is_deleted": false,
      "is_recommended": false,
      "create_at": "2026-09-24T11:22:01.682832",
      "view_count": 1,
      "like_count": 0,
      "user_id": 20,
      "categories": [],
      "user": {
        "id": 20,
        "slug": "jjqczj",
        "nickname": "芜湖市鸠江区财政局",
        "is_superuser": false
      },
      "content_snippet": "…本次泵站托管范围包括三座提升站…",
      "matched_terms": ["泵站"],
      "matched_fields": ["title", "content"]
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "has_next": false,
  "total_pages": 1,
  "elapsed_ms": 1.2
}
```

**前端高亮**：后端不返回 `<em>` / `<mark>` 等高亮 HTML，只返回纯文本与 `matched_terms`。前端对 `title` / `content_snippet` 做大小写不敏感匹配并包 `<mark>`（先转义文本再拼接 HTML，或用文本节点分段渲染）。`matched_fields` 可用于展示「标题命中 / 正文命中」标签。

**失败**：
- `422` 缺少 `keyword`、纯空白、超过 50 字、`scope` 非法。
- 搜索词中的 `%` / `_` 按字面量匹配，不是通配符。

> 性能提示：当前为 `ILIKE` 顺序扫描；数据量很大时再评估 `pg_trgm` 索引。高亮在后端不做，避免富文本 XSS。

### GET `/articles/infinite`

无限滚动**游标翻页**列表，可见范围与 [GET `/articles/`](#get-articles) 完全一致（匿名=公开全量；普通用户=固定只看自己；超管=全量可过滤）。

**这是前台文章列表与「查看用户文章」的正式加载方式（无限滚动）**：文章列表首页/滚动加载、用户主页文章列表都用它；`GET /articles/` 的 `page` 分页留给后台管理列表、回收站与搜索定位，两者不要混用在同一页面流。

**查询参数**：

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| limit | int | 20 | 每批条数（1~100） |
| cursor | string | 无 | 游标，上一页返回的 `next_cursor`（不透明字符串，勿解析） |
| category_id | int | 无 | 按**二级分类** id 精确过滤 |
| user_id | int | 无 | 按作者过滤（仅超管生效，普通用户被强制收敛为本人） |
| is_deleted | bool | false | `true` 时查回收站 |
| keyword | string | 无 | 标题模糊搜索（多词空格分隔 AND，1~50 字） |
| sort | `create_at` \| `id` | 按场景 | 排序字段，均为**倒序**：不传时带 `user_id` 过滤（查看用户文章）默认 `create_at`；否则匿名默认 `create_at`、登录默认 `id`（同 `GET /articles/`） |

**响应** `200`：`ArticleInfiniteOut`：

| 字段 | 类型 | 说明 |
|------|------|------|
| data | `ArticleOut[]` | 本批文章（元素结构同 `GET /articles/` 的 `data` 元素） |
| limit | int | 实际生效的批大小 |
| has_more | bool | 是否还有更多 |
| next_cursor | string \| null | 下一页游标；`has_more=false` 时为 `null` |

```json
{
  "data": [ { "id": 265, "slug": "f46bd9b7776c42e4", "...": "…同 ArticleOut…" } ],
  "limit": 20,
  "has_more": true,
  "next_cursor": "eyJpIjogMjY1LCAiYyI6ICIyMDI2LTA5LTI0VDExOjIyOjAxLjY4MjgzMiJ9"
}
```

**游标翻页用法**：
1. 文章列表首页 `GET /articles/infinite?limit=20`（不传 `cursor`）；
2. `has_more=true` 时把 `next_cursor` 原样拼进下一次请求 `?cursor=…`；`has_more=false` 表示到底（`next_cursor` 为 `null`）；
3. 游标是**不透明串**，按 `(排序字段, id)` 双键定位：同一发布时间的多篇文章翻页**不重复、不遗漏**；`sort` 或过滤条件变了就从第一页重新开始。

**查看用户文章**：`GET /articles/infinite?user_id=<作者id>&limit=20`，同样无限滚动到底。不传 `sort` 时**默认按发布时间倒序**（该作者最新发布在前），滚动追加 `next_cursor` 翻页；超管可看任意作者，普通用户只能看自己（`user_id` 被强制收敛为本人，见下方可见范围说明）。示例：`GET /articles/infinite?user_id=20&limit=20`。

**失败**：
- `400 {"detail": "无效的游标"}`：`cursor` 格式非法（无法解析或缺键）。注意游标**不防篡改**：它是不带签名的定位锚点，伪造的游标只可能把翻页窗口移到你可见范围内的任意位置，可见范围始终由服务端收敛。
- `422`：`limit` 超出 1~100、`keyword` 超 50 字等格式问题。

### GET `/articles/stats`（需登录）

后台概览的**发布量统计**，口径随角色不同（服务端决定，前端直接展示 `label` + `count`）：

| 调用者 | scope | 口径 |
|--------|-------|------|
| 超管 | `month` | 本月新增文章（全站，按发布时间，本月 1 日 0 点起） |
| 普通用户 | `half_month` | 我的近半月发布（本人，近 15 天） |

**响应** `200`：`ArticleStatsOut`：

| 字段 | 类型 | 说明 |
|------|------|------|
| scope | `month` \| `half_month` | 统计口径标识 |
| label | string | 展示文案，如 `本月新增文章` |
| count | int | 命中文章数 |
| start_at | datetime | 统计窗口开始 |
| end_at | datetime | 统计窗口结束 |

```json
{ "scope": "month", "label": "本月新增文章", "count": 12, "start_at": "2026-11-01T00:00:00", "end_at": "2026-11-25T13:10:00.123456" }
```

### POST `/articles/`（需登录）

**请求体**：

```json
{
  "title": "2026年支出预算表公示",
  "content": "正文内容……",
  "cover_img_slug": "0bee5133169c4e888c147aba8864fa14.png",
  "is_recommended": true,
  "category_ids": [2]
}
```

| 字段 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| title | string | ✓ | — | 标题 |
| content | string | ✗ | null | 正文（富文本原样存储） |
| cover_img_slug | string | ✗ | null | 封面图 slug（来自 `POST /image/` 返回） |
| is_recommended | bool | ✗ | false | 是否推荐 |
| category_ids | int[] | ✗ | [] | **二级分类** id 列表；含一级分类或不存在的 id → 400 |
| user_id | int | ✗ | 当前登录用户 | **仅超管**：指定发布主体；普通用户传他人 → `403 无权指定其他用户发布` |
| create_at | datetime | ✗ | 服务器当前时间 | **仅超管**：指定发布时间（ISO 8601，如 `2019-12-31T23:59:59`）；普通用户传入被忽略 |

**成功** `201`：`ArticleDetailOut`（比列表多 `content` 字段，结构见 [11. 通用数据结构](#11-通用数据结构)）。

**失败**：`400` 分类无效；`403` 普通用户指定他人为作者；`422` 缺 `title`。

### GET `/articles/{slug}`

公开详情。**每次成功访问 `view_count` +1**（已删文章 `404` 且不计数）。

**响应** `200`：

```json
{
  "id": 1,
  "slug": "bee38b58a04d4e68",
  "cover_img_slug": "0bee5133169c4e888c147aba8864fa14.png",
  "title": "2026年支出预算表公示",
  "content": "正文内容……",
  "is_deleted": false,
  "is_recommended": true,
  "create_at": "2026-10-27T13:01:37.520947",
  "view_count": 1,
  "like_count": 0,
  "user_id": 1,
  "categories": [
    {"id": 2, "name": "泵站托管", "sort": 0, "children": []}
  ],
  "user": {
    "id": 1,
    "slug": "5ab74e52a00a",
    "nickname": "管理员",
    "is_superuser": true
  }
}
```

**失败**：`404 文章不存在`（含已删除）。

> 封面图展示：`<img src="{BASE}/image/{cover_img_slug}">` 默认返回 WebP 预览图；原图加 `?file_type=raw`（简写 `?raw=1`）。

### PATCH `/articles/{slug}`（需登录）

**权限**：作者本人，或超管。他人 → `403 无权修改他人文章`。

只更新传入字段：

```json
{"title": "2026年支出预算表（修订）", "is_recommended": true, "category_ids": [2]}
```

**null 语义**（重要）：

- 可空字段（`content` / `cover_img_slug` / `category_ids`）显式传 `null` 表示**清空**
- 非空字段（`title` / `is_recommended` / `user_id` / `create_at`）传 `null` → `400`
- `category_ids` 传入时**整体替换**关联分类（不是合并）
- 删除/恢复不走 PATCH：见下方 `DELETE` 与 `restore`

**超管专属字段**（普通用户请求中出现会被**忽略**，不影响正文类字段生效）：

| 字段 | 类型 | 说明 |
|------|------|------|
| user_id | int | 改发布作者（≥1） |
| create_at | datetime | 改发布时间 |

**对所有人**：`view_count` / `like_count` **不可**通过 PATCH 修改（浏览量走详情访问自增，点赞走 like 接口）。

**成功** `200`：`ArticleDetailOut`。**失败**：`400` / `403` / `404`。

### POST `/articles/{slug}/like`

公开（无需 token），匿名点赞，每次调用 `like_count` +1。可配合 localStorage 限制同一浏览器重复点赞。

**响应** `200`：

```json
{"like_count": 1}
```

**失败**：`404` 文章不存在或已删除。

### DELETE `/articles/{slug}`（需登录）

软删除：移入回收站（`is_deleted = true`），前台列表/详情一律 `404`。

**权限**：作者本人，或超管。他人 → `403 无权删除他人文章`。

**成功** `204` 空 body；**失败** `403` / `404`。

### POST `/articles/{slug}/restore`（需登录）

恢复回收站文章，重新出现在正常列表。对未删除文章调用是**幂等空操作**。

**权限**：作者本人，或超管。他人 → `403 无权恢复他人文章`。

**成功** `200`：`ArticleDetailOut`。**失败**：`401`；`403`；`404`。

### POST `/articles/batch-category`（仅超管）

后台批量把多篇文章**加入**或**移出**一个二级分类。普通用户调用 → `403 仅超级管理员可管理文章分类`（属分类管理操作）。

**请求体**：

```json
{
  "slugs": ["bee38b58a04d4e68", "832b55552c61424f"],
  "category_id": 2,
  "mode": "add"
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| slugs | string[] | ✓ | 至少 1 个，服务端去重后处理 |
| category_id | int | ✓ | 目标二级分类 id |
| mode | string | ✓ | `add` 加入 / `remove` 移出 |

**语义**：幂等（`add` 不产生重复关联）；只操作未删除文章；任一 slug 不存在或分类无效 → **整批 400 不生效**。

**成功** `200`（`affected` = 实际处理的文章数）：

```json
{"affected": 1}
```

**失败**：`400` 一级分类 / slug 不存在；`422` slugs 为空或 mode 非法。

### 后台回收站完整流程示例

```js
// 1. 枚举已删文章
const trash = await get("/articles/?is_deleted=true");
// 2. 恢复选中
await post(`/articles/${slug}/restore`);
// 3. 恢复后出现在正常列表
const list = await get("/articles/");
```

### 后台按标题搜索定位编辑流程示例

```js
// 1. 按标题搜索（多词空格分隔 AND；超管搜全量，普通用户只搜自己）
const { data } = await get("/articles/?keyword=" + encodeURIComponent("泵站 检修"));
// 2. 取目标项 slug 后编辑（超管可同时改 title / content / category_ids / user_id / create_at）
await patch(`/articles/${data[0].slug}`, { title: "新标题" });
// 3. 回收站里先搜后恢复：GET /articles/?keyword=泵站&is_deleted=true → POST /articles/{slug}/restore
```

---

## 8. 图片模块 `/image`

### POST `/image/`（需登录）

上传图片，`multipart/form-data`，字段名 `file`。服务端自动生成 WebP 预览图（透明背景保留）。

**支持格式**（按 part 的 `Content-Type` 白名单，PIL 均可解码出预览）：

| 扩展名 | MIME |
|--------|------|
| `.jpg` `.jpeg` | `image/jpeg` |
| `.png` | `image/png` |
| `.gif` | `image/gif` |
| `.webp` | `image/webp` |
| `.bmp` | `image/bmp` / `image/x-ms-bmp` |
| `.tif` `.tiff` | `image/tiff` |
| `.ico` | `image/x-icon` / `image/vnd.microsoft.icon` |

> 不在白名单（如 `image/heic`、`image/svg+xml`、`image/avif`）→ `400 不支持的图片类型「…」`。HEIC / AVIF / SVG 需额外解码插件，当前未放开。

**大小限制**：默认 **30MB**（服务端环境变量 `MAX_IMAGE_SIZE_MB` 可调）。超出 → `400 图片大小超过限制（最大 30MB）`；空文件 → `400 文件内容为空`；内容损坏 → `400 不是有效的图片文件（内容可能已损坏或格式不符）`。

**上传失败详情**（均为 `400`，`detail` 为字符串，可直接 toast）：

| detail | 场景 |
|--------|------|
| `不支持的图片类型「…」，仅支持 JPG、PNG、GIF、WebP、BMP、TIFF、ICO 格式` | `Content-Type` 不在白名单（含实际收到的 MIME） |
| `图片大小超过限制（最大 30MB）` | 超过 `MAX_IMAGE_SIZE_MB` |
| `文件内容为空` | 0 字节文件 |
| `不是有效的图片文件（内容可能已损坏或格式不符）` | MIME 合法但 PIL 无法解码 |
| `服务器磁盘空间已满，请联系管理员清理后重试` | 服务器磁盘满（`ENOSPC`） |
| `服务器存储目录无写入权限，请联系管理员` | 上传目录无写权限 |
| `文件保存到服务器失败，请稍后重试` | 其他落盘 I/O 错误 |
| `图片处理失败，请更换图片后重试` | 生成 WebP 预览图时未预期错误 |

> 上述失败均**不会**在磁盘留下半成品、不会写入数据库。

**上传进度（前端）**：图片与文档**共用**同一套进度封装。浏览器原生只有 `XMLHttpRequest.upload.onprogress` 能拿到已发送字节（`fetch` 不行）。服务端为分块流式落盘，不会整文件进内存；进度条反映的是**客户端已发出的字节**，到 100% 后图片还要生成 WebP 预览、文档还要写库，需等 Promise resolve 才算完成。

```js
/**
 * 带进度 + 可取消的上传（图片 / 文档通用）
 * @param {string} url          `${BASE}/image/` 或 `${BASE}/document/`
 * @param {File}   file         <input type="file"> 的 File
 * @param {string} token        JWT
 * @param {object} [opts]
 * @param {(p: {ratio:number, loaded:number, total:number}) => void} [opts.onProgress]
 *        ratio ∈ [0,1]；发送完毕后服务端处理期间不会再来进度事件
 * @param {AbortSignal} [opts.signal] 取消上传（调用 signal.abort()）
 * @returns {Promise<object>}   成功时为 UploadResult JSON
 */
function uploadWithProgress(url, file, token, { onProgress, signal } = {}) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    // 切勿手动 set Content-Type —— multipart boundary 必须由浏览器生成

    xhr.upload.onprogress = (e) => {
      if (onProgress && e.lengthComputable) {
        onProgress({ ratio: e.loaded / e.total, loaded: e.loaded, total: e.total });
      }
    };

    xhr.onload = () => {
      let body = null;
      try {
        body = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch {
        /* 非 JSON 响应忽略 */
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(body);
        return;
      }
      const detail = body && body.detail;
      let message = `上传失败（HTTP ${xhr.status}）`;
      if (typeof detail === "string") message = detail;
      else if (Array.isArray(detail) && detail[0]) message = detail[0].msg || message;
      const err = new Error(message);
      err.status = xhr.status;
      err.detail = detail;
      reject(err);
    };
    xhr.onerror = () => reject(new Error("网络错误，上传失败"));
    xhr.onabort = () => {
      const err = new Error("上传已取消");
      err.name = "AbortError";
      reject(err);
    };
    if (signal) {
      if (signal.aborted) {
        xhr.abort();
        return;
      }
      signal.addEventListener("abort", () => xhr.abort(), { once: true });
    }

    const form = new FormData();
    form.append("file", file); // 字段名固定为 file
    xhr.send(form);
  });
}
```

**图片上传示例（含一键取消）**：

```html
<input type="file" id="imgInput" accept="image/jpeg,image/png,image/gif,image/webp,image/bmp,image/tiff" />
<progress id="imgProgress" max="1" value="0" hidden></progress>
<button id="imgCancel" type="button" hidden>取消上传</button>
```

```js
let imgController = null;

async function uploadImageOnce(file, token) {
  // 任何时刻（包括进度未到 100%）都可取消
  imgController = new AbortController();
  cancelBtn.hidden = false;
  progressEl.hidden = false;
  progressEl.value = 0;
  const onAbortClick = () => imgController.abort(); // 一键取消：断开连接，服务端清半成品
  cancelBtn.onclick = onAbortClick;

  try {
    setUiState("uploading");
    const result = await uploadWithProgress(`${BASE}/image/`, file, token, {
      onProgress: ({ ratio }) => (progressEl.value = ratio),
      signal: imgController.signal,
    });
    setUiState("processing"); // 已发完，服务端生成 WebP 预览中
    // result.url / result.raw_url 可直接拼 <img src>
    setUiState("done");
  } catch (err) {
    if (err.name === "AbortError") setUiState("cancelled");
    else showToast(err.message);
  } finally {
    cancelBtn.hidden = true;
    imgController = null;
  }
}
```

**文档上传示例**（同一函数，换 URL）：

```js
const controller = new AbortController();
cancelBtn.onclick = () => controller.abort(); // 进度未到 100% 也可随时取消

try {
  const result = await uploadWithProgress(`${BASE}/document/`, docFile, token, {
    onProgress: ({ ratio, loaded, total }) => {
      progressEl.value = ratio;
      sizeLabel.textContent = `${formatBytes(loaded)} / ${formatBytes(total)}`;
    },
    signal: controller.signal,
  });
  // result.url 为下载地址（需带 Authorization，见文件模块）
} catch (err) {
  if (err.name === "AbortError") console.info("已取消");
  else showToast(err.message);
}
```

> **取消语义**：`xhr.abort()` 会立刻断开 HTTP 连接；服务端 `write_upload_stream` 捕获 `ClientDisconnect` 后删除已写入的半成品，**不会**入库、不会在 `uploads/` 残留。取消在 0%~100% 任意时刻生效。

> 前端选择文件后建议先 `file.size` 与允许上限比对（图片 30MB / 文档 50MB），不合法直接提示，避免白传。

> 浏览器上传时确保 `File.type` 非空（如 `.png` → `image/png`），为空会返回 `400`。

**成功** `200`：

```json
{
  "filename": "photo.png",
  "slug": "0bee5133169c4e888c147aba8864fa14.png",
  "content_type": "image/png",
  "size_bytes": 79,
  "url": "/image/0bee5133169c4e888c147aba8864fa14.png",
  "raw_url": "/image/0bee5133169c4e888c147aba8864fa14.png?file_type=raw"
}
```

| 字段 | 说明 |
|------|------|
| filename | 原始文件名 |
| slug | 文件标识（含扩展名），可用于 `cover_img_slug` |
| content_type | 上传时的 MIME |
| size_bytes | 落盘字节数 |
| url | **预览图**相对地址（拼 BASE 后可直接 `<img src>`） |
| raw_url | **原图**相对地址（`?file_type=raw`） |

> `slug` **保留原始扩展名**，可直接用于文章 `cover_img_slug` 与 `<img src>`。

### POST `/image/batch/`（需登录）

一次提交多张图片（多选上传）。表单字段名为 **`files`**（每个文件一个同名 part）。

**请求**（`multipart/form-data`）：

```
files: <二进制图片 1>
files: <二进制图片 2>
...
```

- 单次最多 **20** 个文件（服务端 `MAX_BATCH_FILES`），超出 → `400 单次最多上传 20 个文件`。
- 先**整批校验类型**，再逐个落盘；单文件大小上限（30MB）、空文件、类型白名单与 `POST /image/` 完全一致。
- **整批原子**：任一文件失败 → `400`，整批不生效——不产生部分图片记录，也不残留磁盘文件。`detail` 会指明第几个文件，如 `第 2 个文件「bad.png」：不是有效的图片文件（内容可能已损坏或格式不符）`。

**成功** `200`：`UploadResult[]`（顺序与请求中 `files` 一致）：

```json
[
  {
    "filename": "a.png",
    "slug": "5894e8c2bc824d0abd7ed539115cb6b9.png",
    "content_type": "image/png",
    "size_bytes": 79,
    "url": "/image/5894e8c2bc824d0abd7ed539115cb6b9.png",
    "raw_url": "/image/5894e8c2bc824d0abd7ed539115cb6b9.png?file_type=raw"
  },
  {
    "filename": "b.png",
    "slug": "6b83f0aa7c1e4aabb9b0c8c4d3f6a111.png",
    "content_type": "image/png",
    "size_bytes": 79,
    "url": "/image/6b83f0aa7c1e4aabb9b0c8c4d3f6a111.png",
    "raw_url": "/image/6b83f0aa7c1e4aabb9b0c8c4d3f6a111.png?file_type=raw"
  }
]
```

**失败**：`400`（逐文件定位原因）/ `401` 未登录 / `422` 未携带任何文件。

> 前端多选：`<input type="file" multiple>` 后逐个 `form.append("files", file)`；进度可用 `uploadWithProgress` 封装（本模块 POST `/image/` 下方），多 part 时反映总上传进度。

**失败**：`400` 见上方失败详情表；`401` 未登录。

### GET `/image/`（需登录）

分页列表，按 `id` 倒序（最新上传在前）。**含上传者信息**。

**可见范围**：超管看到**全部**；普通用户只看到**自己上传的**。

**查询参数**：`page`（默认 1）、`page_size`（默认 30，1~100）。

**响应** `200`：

```json
{
  "data": [
    {
      "id": 1,
      "slug": "0bee5133169c4e888c147aba8864fa14.png",
      "raw_filename": "photo.png",
      "mime_type": "image/png",
      "size_bytes": 79,
      "user_id": 1,
      "view": 0,
      "uploaded_at": "2026-10-27T13:01:37.493067",
      "user": {
        "id": 1,
        "slug": "5ab74e52a00a",
        "nickname": "管理员",
        "is_superuser": true
      }
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 30,
  "has_next": false,
  "total_pages": 1
}
```

> `user` 为上传者（业务层关联）；对应用户不存在时为 `null`。

**失败**：`401` 未登录。

### GET `/image/{slug}`

**公开**（文章封面等前台场景依赖，不限制上传者）。返回图片文件本体（浏览器可直接打开）。**每次成功访问 `view` +1**。

**查询参数**：

| 参数 | 类型 | 说明 |
|------|------|------|
| `file_type` | `preview`（默认） / `raw` | `preview`=WebP 预览图（自动压缩，`Content-Type: image/webp`）；`raw`=原图（`Content-Type` 为上传时的 MIME） |
| `raw` | bool，默认 `false` | `?raw=1` 等价于 `?file_type=raw`，方便前端直接拼地址 |

**响应头**：`Content-Disposition: inline`、`Cache-Control: public, max-age=604800`、`X-Content-Type-Options: nosniff`。

示例：`<img src="{BASE}/image/0bee5133169c4e888c147aba8864fa14.png">`（列表/正文用预览图省流量）；
点开看原图用 `{BASE}/image/0bee5133169c4e888c147aba8864fa14.png?raw=1`。

**失败**：`404 Image not found`。

### PATCH `/image/{slug}`（需登录）

仅**上传者本人或超管**可改展示名。**不替换文件内容**。

**请求体**：

```json
{"raw_filename": "新图片名.png"}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| raw_filename | string | ✓ | 1~255 字符，空串 422 |

**成功** `200`：`ImageOut`（`raw_filename` 已更新）。**失败**：`401`；`403 无权限操作该文件`；`404`；`422`。

### DELETE `/image/{slug}`（需登录）

仅**上传者本人或超管**可删：同时清理 **DB 记录 + 原图 + WebP 预览图**，不可恢复。

**成功** `204` 空 body。**失败**：`401`；`403`；`404`（已删再删也是 404）。

---

## 9. 文件模块 `/document`

### POST `/document/`（需登录）

上传文档，字段名 `file`（按 `Content-Type` 白名单校验）。

**支持格式**：

| 类别 | 扩展名 | MIME |
|------|--------|------|
| 文本/数据 | `.txt` | `text/plain` |
| | `.csv` | `text/csv` / `application/csv` |
| | `.md` | `text/markdown` |
| | `.rtf` | `application/rtf` / `text/rtf` |
| PDF | `.pdf` | `application/pdf` |
| Word | `.doc` | `application/msword` |
| | `.docx` | `application/vnd.openxmlformats-officedocument.wordprocessingml.document` |
| | `.docm` | `application/vnd.ms-word.document.macroEnabled.12` |
| Excel | `.xls` | `application/vnd.ms-excel` |
| | `.xlsx` | `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` |
| | `.xlsm` | `application/vnd.ms-excel.sheet.macroEnabled.12` |
| PPT | `.ppt` | `application/vnd.ms-powerpoint` |
| | `.pptx` | `application/vnd.openxmlformats-officedocument.presentationml.presentation` |
| | `.pptm` | `application/vnd.ms-powerpoint.presentation.macroEnabled.12` |
| OpenDocument | `.odt` `.ods` `.odp` | `application/vnd.oasis.opendocument.*` |
| 压缩包 | `.zip` | `application/zip` / `application/x-zip-compressed` |
| | `.7z` | `application/x-7z-compressed` |
| | `.rar` | `application/vnd.rar` / `application/x-rar-compressed` |
| | `.gz` `.tgz` | `application/gzip` / `application/x-gzip` |
| | `.tar` | `application/x-tar` |
| 电子书 | `.epub` | `application/epub+zip` |

**大小限制**：默认 **50MB**（服务端环境变量 `MAX_DOCUMENT_SIZE_MB` 可调）。超出 → `400 文件大小超过限制（最大 50MB）`；空文件 → `400 文件内容为空`。

**上传失败详情**（均为 `400`，`detail` 为字符串，可直接 toast）：

| detail | 场景 |
|--------|------|
| `不支持的文件类型「…」，仅支持 txt、csv、md、rtf、pdf、doc、docx、docm、xls、xlsx、xlsm、ppt、pptx、pptm、odt、ods、odp、zip、7z、rar、gz、tar、epub 格式` | `Content-Type` 不在白名单（含实际收到的 MIME，为空显示 `未知`） |
| `文件大小超过限制（最大 50MB）` | 超过 `MAX_DOCUMENT_SIZE_MB` |
| `文件内容为空` | 0 字节文件 |
| `服务器磁盘空间已满，请联系管理员清理后重试` | 服务器磁盘满（`ENOSPC`） |
| `服务器存储目录无写入权限，请联系管理员` | 上传目录无写权限（`EACCES` / `EPERM`） |
| `文件保存到服务器失败，请稍后重试` | 其他落盘 I/O 错误 |

> 上述失败均**不会**在磁盘留下半成品、不会写入数据库。

**上传进度**：与图片完全同一套封装——把 URL 换成 `${BASE}/document/` 即可，支持进度条与 `AbortController` 取消（完整 `uploadWithProgress` 见 [8. 图片模块](#8-图片模块-image)）。

```js
const result = await uploadWithProgress(`${BASE}/document/`, file, token, {
  onProgress: ({ ratio }) => (progressEl.value = ratio),
  signal: abortController.signal,
});
// result.url 为下载地址（下载需带 Authorization，见下方 GET /document/{slug}）
```

**成功** `200`：

```json
{
  "filename": "报告.pdf",
  "slug": "ed9134a751e34f0fa50e5f879b92c647.pdf",
  "content_type": "application/pdf",
  "size_bytes": 8,
  "url": "/document/ed9134a751e34f0fa50e5f879b92c647.pdf",
  "raw_url": null
}
```

| 字段 | 说明 |
|------|------|
| filename | 原始文件名 |
| slug | 文件标识（含扩展名） |
| content_type | 上传时的 MIME |
| size_bytes | 落盘字节数 |
| url | **下载**相对地址（拼 BASE 后 `window.open` 或 fetch 转 blob） |
| raw_url | 固定 `null`（文档无预览/原图之分） |

### POST `/document/batch/`（需登录）

一次提交多个文件。表单字段名为 **`files`**（每个文件一个同名 part）。

**请求**（`multipart/form-data`）：

```
files: <二进制文件 1>
files: <二进制文件 2>
...
```

- 单次最多 **20** 个文件（服务端 `MAX_BATCH_FILES`），超出 → `400 单次最多上传 20 个文件`。
- 先**整批校验类型**，再逐个落盘；单文件大小上限（50MB）、空文件、类型白名单与 `POST /document/` 完全一致。
- **整批原子**：任一文件失败 → `400`，整批不生效——不产生部分记录，也不残留磁盘文件。`detail` 指明第几个文件，如 `第 2 个文件「empty.txt」：文件内容为空`。

**成功** `200`：`UploadResult[]`（`raw_url` 恒为 `null`，顺序与请求一致）：

```json
[
  {
    "filename": "a.txt",
    "slug": "ed9134a751e34f0fa50e5f879b92c647.txt",
    "content_type": "text/plain",
    "size_bytes": 5,
    "url": "/document/ed9134a751e34f0fa50e5f879b92c647.txt",
    "raw_url": null
  }
]
```

**失败**：`400`（逐文件定位原因）/ `401` 未登录 / `422` 未携带任何文件。

**失败**：`400` 见上方失败详情表；`401` 未登录。

### GET `/document/`（需登录）

分页列表，**含上传者信息**。默认按**上传时间倒序**（最新在前）。

**可见范围**：超管看到**全部**；普通用户只看到**自己上传的**。

**查询参数**：`page`（默认 1）、`page_size`（默认 30，1~100），另支持 `sort`（均倒序，非法值 422）：

| 值 | 含义 |
|----|------|
| `uploaded_at`（默认） | 上传时间倒序 |
| `view` | 浏览量倒序（最热在前） |

示例：`GET /document/?sort=view&page=1&page_size=30`

**响应** `200`：

```json
{
  "data": [
    {
      "id": 1,
      "slug": "ed9134a751e34f0fa50e5f879b92c647.pdf",
      "raw_filename": "报告.pdf",
      "mime_type": "application/pdf",
      "size_bytes": 8,
      "user_id": 1,
      "view": 0,
      "uploaded_at": "2026-10-27T13:01:37.511184",
      "user": {
        "id": 1,
        "slug": "5ab74e52a00a",
        "nickname": "管理员",
        "is_superuser": true
      }
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 30,
  "has_next": false,
  "total_pages": 1
}
```

**失败**：`401` 未登录。

### GET `/document/{slug}`（公开）

读取文件（带原始文件名）。**每次成功访问 `view` +1**。

**权限**：公开读取（无需登录）；改名/删除需上传者本人或超管。

**查询参数**：

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `inline` | bool | `false` | `true`=浏览器内联打开（`Content-Disposition: inline`），供 `<iframe>` 在线预览 PDF 等；`false`=作为附件下载 |

**响应**：文件二进制流，`Content-Type` 为上传时的 MIME，`Cache-Control: public, max-age=604800`，
`X-Content-Type-Options: nosniff`。默认 `Content-Disposition: attachment`；`?inline=true` 时为 `inline`。

前端下载示例：

```js
// 需带 Authorization 头；window.open 无法带自定义头时用 fetch 转 blob
const res = await fetch(`${BASE}/document/${slug}`, {
  headers: { Authorization: `Bearer ${token}` },
});
const blob = await res.blob();
// 触发下载…
```

**失败**：`404 Document not found`。

### PATCH `/document/{slug}`（需登录）

仅**上传者本人或超管**可改文档展示名（下载时 `Content-Disposition` 的文件名）。**不替换文件内容**，`slug` / `size_bytes` / `uploaded_at` 不变。

**请求体**：

```json
{"raw_filename": "2026年审计报告（修订）.pdf"}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| raw_filename | string | ✓ | 新展示名，1~255 字符，空串 422 |

**成功** `200`：`DocumentOut`（`raw_filename` 已更新）。

**失败**：

| 状态码 | detail | 场景 |
|--------|--------|------|
| 401 | `未提供认证凭据` 等 | 未登录 / token 无效 |
| 403 | `无权限操作该文件` | 已登录但不是上传者且非超管 |
| 404 | `Document not found` | slug 不存在 |
| 422 | detail 数组 | `raw_filename` 为空或超长 |

### DELETE `/document/{slug}`（需登录）

仅**上传者本人或超管**可删：同时清理 **DB 记录与磁盘文件**，不可恢复。删除后 `GET /document/{slug}` 与列表均不再返回。

**成功** `204` 空 body。

**失败**：

| 状态码 | detail | 场景 |
|--------|--------|------|
| 401 | `未提供认证凭据` 等 | 未登录 / token 无效 |
| 403 | `无权限操作该文件` | 已登录但不是上传者且非超管 |
| 404 | `Document not found` | slug 不存在（已删再删也是 404） |

```js
// 前端删除示例
async function deleteDocument(slug) {
  const res = await fetch(`${BASE}/document/${slug}`, {
    method: "DELETE",
    headers: { Authorization: `Bearer ${token}` },
  });
  if (res.status === 204) return true;
  // 403 → 提示无权限；404 → 已被删除，刷新列表即可
  throw new Error(await parseDetail(res));
}
```

---

## 10. 操作日志模块 `/logs`

### GET `/logs/`（需登录）

分页查询**操作日志**（审计），按 `created_at` 倒序（同刻按 `id` 倒序）。日志在文章/图片/文档/用户等写操作时自动落库，记录操作类型、对象、操作者与客户端信息。

**可见范围**：与 `GET /articles/` 同约定——**超管**查全量（可按 `operator_id` 过滤）；**普通用户**固定只看**本人**的操作日志（`operator_id` 参数被忽略）。

**查询参数**：

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| page | int | 1 | 页码（≥1） |
| page_size | int | 20 | 每页条数（1~100） |
| action | string | 无 | 操作类型精确过滤，如 `create_article` / `update_article` / `delete_article` |
| object_type | string | 无 | 对象类型精确过滤，如 `article` / `image` / `document` / `account` |
| result | string | 无 | `success` / `failed` |
| operator_id | int | 无 | 操作者用户 id（≥1）。**仅超管生效**；普通用户固定只看本人，传入被忽略 |

**响应** `200`：`PageResponse[OperationLogOut]`，`data` 元素字段：

| 字段 | 类型 | 说明 |
|------|------|------|
| id | int | 日志 id |
| action | string | 操作类型 |
| object_type | string | 对象类型 |
| object_id | string | 对象 id |
| object_name | string \| null | 对象展示名（如标题/文件名） |
| operator_id | int \| null | 操作者用户 id |
| operator_name | string \| null | 操作者用户名 |
| created_at | string | 发生时间，`YYYY-MM-DD HH:MM:SS`（含时分秒） |
| result | string | `success` / `failed` |
| message | string \| null | 补充信息（失败原因等） |
| client_ip | string \| null | 客户端 IP（取 `X-Forwarded-For` 首值，否则直连地址） |
| user_agent | string \| null | User-Agent |

**失败**：
- `401`：未登录。

> 注：日志写入随主请求事务提交；主请求整体失败回滚时，该请求的失败日志也可能不落库（当前已知取舍）。

---

## 11. 积分模块 `/points`

积分用于展示作者活跃度与等级。**计分由服务端自动完成**，前端只需读取；唯一的手工入口是超管调分。

### 计分规则（前端仅作展示说明）

| 行为 | 分值 |
|------|------|
| 首次登录（每天一次） | +2 |
| 发布文章 | +10 |
| 被点赞 | +5 × 质量系数 |
| 被阅读（每满 5 次阅读） | +1 × 质量系数 |
| 上传图片 | +1 |
| 上传文档 | +3 |

质量系数 `Q = min(2.0, 1 + log10(1 + 2×点赞数 + 阅读数/5) / 10)`，四舍五入后最少 1 分。另外还有单篇阅读量、单篇获赞数、累计发文数、连续登录天数的里程碑奖励，均为一次性发放，不乘系数。

**等级**（按累计积分）：

| 等级 | 累计积分门槛 | 等级名 |
|------|--------------|--------|
| Lv1 | 0 | 见习作者 |
| Lv2 | 100 | 撰稿人 |
| Lv3 | 500 | 活跃作者 |
| Lv4 | 2000 | 优质作者 |
| Lv5 | 5000 | 特约作者 |
| Lv6 | 10000 | 社区元老 |

接口返回的 `level` 是本表的**等级序号 1–6**（可直接渲染 `Lv{{ level }}`），`level_points` 是当前等级的门槛积分（满级为最高档 10000）。

### GET `/points/rules`（公开）

积分规则的结构化返回，供前端渲染「规则说明」面板；匿名可访问。数值与后端计分常量同源，前端不要硬编码。

```json
{
  "behaviors": [
    {"action": "publish", "label": "发布文章", "points": 10, "daily_cap": null},
    {"action": "receive_like", "label": "文章被点赞", "points": 5, "daily_cap": 200},
    {"action": "receive_view", "label": "文章被阅读（每 5 次）", "points": 1, "daily_cap": 100},
    {"action": "upload_image", "label": "上传图片", "points": 1, "daily_cap": null},
    {"action": "upload_document", "label": "上传文档", "points": 3, "daily_cap": null},
    {"action": "daily_login", "label": "每日首次登录", "points": 2, "daily_cap": 2}
  ],
  "milestones": {
    "view": [{"threshold": 50, "points": 20}, {"threshold": 200, "points": 50},
             {"threshold": 500, "points": 100}, {"threshold": 1000, "points": 300}],
    "like": [{"threshold": 20, "points": 30}, {"threshold": 50, "points": 80},
             {"threshold": 100, "points": 200}],
    "publish": [{"threshold": 10, "points": 50}, {"threshold": 50, "points": 200},
                {"threshold": 100, "points": 500}],
    "streak": [{"threshold": 7, "points": 20}, {"threshold": 30, "points": 100},
               {"threshold": 100, "points": 500}]
  },
  "levels": [
    {"threshold": 0, "name": "见习作者"},
    {"threshold": 100, "name": "撰稿人"},
    {"threshold": 500, "name": "活跃作者"},
    {"threshold": 2000, "name": "优质作者"},
    {"threshold": 5000, "name": "特约作者"},
    {"threshold": 10000, "name": "社区元老"}
  ],
  "quality": {
    "formula": "Q = 1 + log10(1 + 2×点赞数 + 阅读数/5) / 10（封顶 2.0）",
    "max": 2.0
  }
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| behaviors | array | 行为分列表 |
| behaviors[].action | string | 动作标识，与流水 `action` 对应 |
| behaviors[].label | string | 展示文案 |
| behaviors[].points | int | 基础分（被点赞/被阅读还要乘 Q） |
| behaviors[].daily_cap | int \| null | 每日上限；`null` 表示不限 |
| milestones | object | 四类里程碑：`view` 阅读量 / `like` 单篇获赞 / `publish` 累计发文 / `streak` 连续登录 |
| milestones.*[] | array | 每项 `{threshold, points}`：达到阈值一次性加分，不乘 Q |
| levels | array | 等级档位升序，每项 `{threshold, name}`；数组下标 + 1 即 `level` 序号（Lv1–Lv6） |
| quality.formula | string | 质量系数公式文案（直接展示） |
| quality.max | float | 质量系数封顶值 |

### GET `/points/me`（需登录）

我的积分概览。未登录 `401`。

```json
{
  "total_points": 137,
  "day_points": 11,
  "month_points": 137,
  "level": 2,
  "level_name": "撰稿人",
  "level_points": 100,
  "next_level_points": 500,
  "login_streak": 3,
  "today_points": 11
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| total_points | int | 累计总积分 |
| day_points | int | 当日积分（跨天自动归零） |
| month_points | int | 当月积分（跨月自动归零） |
| level | int | 等级序号 1–6（可直接渲染 `Lv{{ level }}`） |
| level_name | string | 等级名 |
| level_points | int | 当前等级门槛积分（满级为最高档 10000） |
| next_level_points | int \| null | 下一等级门槛积分；已满级为 `null` |
| login_streak | int | 连续登录天数 |
| today_points | int | 今日新增积分（与 `day_points` 同口径，保留给旧前端） |

### GET `/points/users/{user_id}`（公开）

他人积分概览，用于个人主页展示。用户不存在 `404 用户不存在`。

```json
{
  "user_id": 1,
  "nickname": "张三",
  "slug": "a1b2c3d4e5f6",
  "total_points": 137,
  "level": 2,
  "level_name": "撰稿人",
  "level_points": 100
}
```

`level` 为 1–6 序号，`level_points` 为当前档门槛积分（同 `/points/me`）。
```

### GET `/points/records`（需登录）

积分流水，按时间倒序分页（分页约定同 [4. 分页约定](#4-分页约定)）。

- **普通用户**：恒为本人流水；传 `user_id` 会被忽略（不会越权看到他人）。
- **超管**：不传 `user_id` 查全站，传了按该用户筛选。

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| user_id | int | — | 仅超管有效：查看指定用户；普通用户忽略 |
| page | int | 1 | 页码 |
| page_size | int | 20 | 每页条数（1–100） |

```json
{
  "data": [
    {
      "id": 12,
      "user_id": 1,
      "action": "receive_like",
      "source": "behavior",
      "base_points": 5,
      "quality": 1.2,
      "points": 6,
      "article_id": 7,
      "operator_id": null,
      "reason": null,
      "dedup_key": "like:7:3",
      "create_at": "2026-11-29T10:20:31"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "has_next": false,
  "total_pages": 1
}
```

| 字段 | 说明 |
|------|------|
| user_id | 流水归属用户（超管看全站时用于区分） |
| action | 动作标识：`daily_login` / `publish` / `receive_like` / `receive_view` / `upload_image` / `upload_document` / `*_milestone` / `admin_adjust` / `backfill` |
| source | 来源：`behavior` 行为分 / `milestone` 里程碑 / `admin` 管理员调分 |
| base_points / quality / points | 基础分 / 质量系数 / 实际入账分 |
| article_id | 关联文章（无则 `null`） |
| operator_id / reason | 调分操作人与原因（仅 `admin` 有值） |
| dedup_key | 幂等键，前端可忽略 |

### GET `/points/ranking`（公开）

榜单，匿名可访问。

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| period | string | `total` | `day` 日榜 / `month` 月榜 / `total` 总榜；其他值 `422` |
| limit | int | 20 | 条数上限（1–100），超范围 `422` |

```json
{
  "period": "total",
  "items": [
    {
      "rank": 1,
      "user_id": 2,
      "nickname": "超管",
      "slug": "f6e5d4c3b2a1",
      "points": 500,
      "level": 3,
      "level_name": "活跃作者",
      "level_points": 500
    }
  ]
}
```

榜单按当期积分倒序，`rank` 从 1 连续编号；同分时按总积分、用户 ID 稳定排序。日榜/月榜只统计当期已入账的积分。

### POST `/points/adjust`（仅超管）

管理员手工调分。普通用户 `403 仅超级管理员可调整积分`。

```json
{"user_id": 1, "points": -20, "reason": "内容违规扣分"}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| user_id | int | ✓ | 被调分用户 |
| points | int | ✓ | 正数加分、负数扣分，**不能为 0**（`422`） |
| reason | string | ✓ | 调分原因，1–200 字 |

成功 `201`：单条 `PointRecordOut`（`source` 为 `admin`，`action` 为 `admin_adjust`）。扣分不会把总分扣成负数（最低 0，日/月分按实际生效的变动计）。用户不存在 `404 用户不存在`。

### 历史积分回填（一次性脚本）

上线积分系统 v2 时，用 `scripts/backfill_points.py` 按当前文章阅读/点赞与上传量为存量用户补历史分。口径：

- 回填分 = 文章分 + 上传分；文章分 = `Σ(10 + floor(阅读数/5) + 5×点赞数)`（仅未删文章），上传分 = 图片数 ×1 + 文档数 ×3；**Q=1，不计里程碑、日上限与连续登录**。
- 每人一条 `point_record`：`action="backfill"`、`source="backfill"`，幂等键 `backfill:{user_id}`；已存在则跳过，回填 0 分不写流水。
- **只加 `total_points`**，不动 `day_points` / `month_points`（历史分不属于今天/本月，避免首日榜被历史分淹没）。
- 脚本结束打印「新建流水 N 条，本次计入 M 分」；可重复执行，不会重复加分。

```bash
uv run python scripts/backfill_points.py
```

若日后调整回填口径，脚本不会自动纠偏：需先删除该用户 `dedup_key=backfill:{user_id}` 的流水，再反向调整 `point_summary.total_points` 后重跑。

---

## 12. 泵站运行记录 `/station-records`

泵站运行台账：前台专题页（12 站汇总 + 明细分页，匿名可读）与后台管理页（增/改/删，需登录）。
12 个合法泵站清单由后端常量 `app/types.py` 维护，顺序固定（前端下拉仍以 `stationStore` 为准）：

藏墩二站、藏墩一站、大桥泵站、河南汤站、黄山寺排灌站（老站）、黄山寺排灌站（新站）、老坝泵站、童子圩泵站、新坝泵站、姚郭泵站、雍镇泵站、裕溪泵站。

### 运行记录字段（StationRecordOut）

| 字段 | 类型 | 说明 |
|------|------|------|
| id | int | 记录 id |
| station_name | string | 泵站名称，必须是 12 站之一 |
| started_at | string | 开始时间 `YYYY-MM-DD HH:MM:SS` |
| ended_at | string | 结束时间 `YYYY-MM-DD HH:MM:SS`，必须晚于开始时间 |
| run_hours | float | 运行小时，**后端计算**（`(ended_at-started_at)` 秒差 / 3600，保留 2 位小数），客户端传值被忽略 |
| inflow_level | float \| null | 进水池水位（米），可选 |
| outflow_level | float \| null | 出水池水位（米），可选 |
| net_head | float \| null | 净扬程（米），手填，可选 |
| voltage | float | 电压（V） |
| current | float | 电流（A） |
| machine_temp | float \| null | 机温（℃），可选 |
| flow_rate | float \| null | 水泵流量（m³/s），可选 |
| run_status | string | 运行情况：`正常` / `异常` / `停机`，未传默认 `正常` |
| operator | string | 值班人员 |
| created_by | int | 上传账号 `user.id` |
| created_at | string | 创建时间 `YYYY-MM-DD HH:MM:SS` |

### GET `/station-records/public/overview/`（公开）

匿名可读，固定返回 12 条（顺序见上），无记录时 `latest_record=null`、小时与计数为 0。

| 查询参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| year | int | 无 | 自然年口径：`year_run_hours` 统计该年 1 月 1 日 00:00 至次年 1 月 1 日（左闭右开）。与 `start_date`/`end_date` 互斥，同传 → 400 |
| start_date / end_date | string `YYYY-MM-DD` | 无 | 自定义日期范围（**含 end_date 当日**），必须成对提供且 `start_date <= end_date`，否则 400 |

不带任何参数时，`year_run_hours` 按当前自然年统计。

| 字段 | 类型 | 说明 |
|------|------|------|
| station_name | string | 泵站名称 |
| latest_record | StationRecordOut \| null | 该站 `started_at` 最新的一条（同刻取 id 最大），无记录为 `null` |
| month_run_hours | float | 本月累计运行小时（按 `started_at` 归属本月，从 1 日 00:00 起；不随 `year`/日期范围参数变化） |
| year_run_hours | float | 所选范围（`year` 或 `start_date`~`end_date`，缺省为当前自然年）累计运行小时 |
| total_run_hours | float | 历史累计运行小时（含往月，不受范围参数影响） |
| record_count | int | 该站记录总数（不受范围参数影响） |

非法参数（`year=abc`、日期格式错误、区间倒置、`year` 与范围同传）→ 400，detail 如 `无效的日期参数 year`、`start_date 不能晚于 end_date`、`year 与 start_date/end_date 不能同时使用`。

```json
[
  {
    "station_name": "藏墩二站",
    "latest_record": {
      "id": 12, "station_name": "藏墩二站",
      "started_at": "2026-01-03 09:00:00", "ended_at": "2026-01-03 14:00:00",
      "run_hours": 5.0, "inflow_level": 2.1, "outflow_level": 3.4,
      "net_head": 1.3, "voltage": 380.0, "current": 12.5,
      "machine_temp": 46.0, "flow_rate": 0.35, "run_status": "正常",
      "operator": "管理员", "created_by": 1, "created_at": "2026-01-03 14:05:00"
    },
    "month_run_hours": 15.5,
    "year_run_hours": 20.0,
    "total_run_hours": 23.5,
    "record_count": 3
  },
  {
    "station_name": "藏墩一站",
    "latest_record": null,
    "month_run_hours": 0,
    "year_run_hours": 0,
    "total_run_hours": 0,
    "record_count": 0
  }
]
```

### GET `/station-records/public/`（公开）

匿名可读全部账号上传的记录，不做登录态收敛。

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| station_name | string | 无 | 按泵站名过滤（精确匹配） |
| run_status | string | 无 | 按运行情况过滤 |
| start_date / end_date | string `YYYY-MM-DD` | 无 | 按 `started_at` 过滤（**含 end_date 当日**），必须成对提供且 `start_date <= end_date`，否则 400 |
| page | int | 1 | 页码，≥1 |
| page_size | int | 20 | 每页条数，**范围 1~50**（本模块独立上限，与文章列表的 100 不同） |

响应为 `PageResponse<StationRecordOut>`（结构见 [4. 分页约定](#4-分页约定)），排序固定 `started_at DESC, id DESC`。
序号由前端按 `(page - 1) * page_size + index + 1` 计算，后端不返回。

### GET `/station-records/`（需登录）

管理列表；参数与公开明细相同（含 `start_date`/`end_date`，`page_size` 同为 1~50）。
超管看全部，普通账号**强制只看** `created_by = 本人`。

### POST `/station-records/`（需登录）

新增成功返回 `201` + `StationRecordOut`。

必填：`station_name`、`started_at`、`ended_at`、`voltage`、`current`、`operator`；
可选：`inflow_level`、`outflow_level`、`net_head`、`machine_temp`、`flow_rate`、`run_status`（默认 `正常`）。
`run_hours`、`created_by`、`created_at` 为只读，客户端传入会被忽略。
`created_by` 取当前登录用户。

```json
{
  "station_name": "藏墩二站",
  "started_at": "2026-01-01T08:00:00",
  "ended_at": "2026-01-01T18:30:00",
  "voltage": 380.0,
  "current": 12.5,
  "operator": "管理员",
  "inflow_level": 2.1,
  "outflow_level": 3.4,
  "net_head": 1.3,
  "machine_temp": 46.0,
  "flow_rate": 0.35,
  "run_status": "正常"
}
```

响应片段：

```json
{
  "id": 7, "station_name": "藏墩二站",
  "started_at": "2026-01-01 08:00:00", "ended_at": "2026-01-01 18:30:00",
  "run_hours": 10.5, "voltage": 380.0, "current": 12.5,
  "operator": "管理员", "run_status": "正常", "created_by": 1,
  "created_at": "2026-01-01 18:31:02"
}
```

### PATCH `/station-records/{record_id}`（需登录）

本人或超管可改；部分字段更新，返回更新后记录。
显式传 `null` 表示清空可选字段；必填字段传 `null` → 400。
修改 `started_at` 或 `ended_at` 时重算 `run_hours` 并重新校验起讫关系；只改其他字段时 `run_hours` 不变。

```json
{ "started_at": "2026-01-01T09:00:00", "ended_at": "2026-01-01T17:30:00" }
```

→ `run_hours` 变为 `8.5`。

### DELETE `/station-records/{record_id}`（仅超管）

硬删除，成功 `204`（响应体为空）。普通账号（含删除本人记录）一律 403。

### 权限矩阵

| 操作 | 匿名 | 普通账号 | 超级管理员 |
|------|------|----------|-----------|
| 公开总览 / 公开明细 | ✅ | ✅ | ✅ |
| 管理列表 | ❌ 401 | ✅ 仅本人 | ✅ 全部 |
| 新增 | ❌ 401 | ✅ | ✅ |
| 修改 | ❌ 401 | ✅ 仅本人，他人 403 | ✅ 任意 |
| 删除 | ❌ 401 | ❌ 403 | ✅ |

### 错误

| 状态码 | detail | 触发场景 |
|--------|--------|----------|
| 400 | `无效的泵站名称` | 站名不在 12 站内 |
| 400 | `结束时间必须晚于开始时间` | `ended_at <= started_at`（相等也拦） |
| 400 | `运行记录必填字段不能为空` | PATCH 把必填字段显式置 `null` |
| 400 | `无效的运行情况` | `run_status` 不在 `正常/异常/停机` |
| 401 | `未提供认证凭据` | 管理接口未带 token |
| 403 | `无权修改他人运行记录` | PATCH 非本人且非超管 |
| 403 | `仅超级管理员可删除泵站运行记录` | 普通账号 DELETE |
| 404 | `运行记录不存在` | 记录 id 不存在 |
| 422 | （FastAPI 默认结构） | 缺必填字段 / 类型错误 / `page_size` 超 50 |

### 操作日志

增/改/删均写操作日志（`object_type="station_record"`，`object_id` 为记录 id，`object_name` 为「站名 开始时间」）：

| 动作 | action |
|------|--------|
| 新增 | `create_station_record` |
| 修改 | `update_station_record` |
| 删除 | `delete_station_record` |

日志可经 `GET /logs/`（`object_type=station_record`）查询；日志写失败不影响主操作。

> Excel 导入 / 导出 / 模板三个接口及响应字段见 [§15 账户头像与运行记录 Excel 导入导出](#15-账户头像与运行记录-excel-导入导出)。

---
## 13. 通用数据结构

### TokenOut

| 字段 | 类型 | 说明 |
|------|------|------|
| access_token | string | JWT，放 `Authorization: Bearer <此处>` |
| token_type | string | 固定 `"bearer"` |

### UserOut

| 字段 | 类型 | 说明 |
|------|------|------|
| id | int | 主键 |
| slug | string | URL 唯一标识 |
| nickname | string | 展示名 |
| is_superuser | bool | 是否超级管理员（默认账号 `ruanfumin` 为 `true`） |

> 不返回 `username` / 密码。前端可用 `is_superuser` 控制管理入口显隐。

### CategoryOut

| 字段 | 类型 | 说明 |
|------|------|------|
| id | int | 主键 |
| name | string | 名称（允许重名） |
| parent_id | int | `0` = 一级分类，否则为二级分类 |
| sort | int | 越小越靠前 |

### CategoryTree

`CategoryOut` 去掉 `parent_id`，增加 `children: CategoryTree[]`（二级恒为 `[]`）。

### ArticleOut（列表） / ArticleDetailOut（详情）

| 字段 | 类型 | 说明 |
|------|------|------|
| id | int | 主键 |
| slug | string | 操作文章的唯一键 |
| cover_img_slug | string \| null | 封面图 slug → `GET /image/{slug}` |
| title | string | 标题 |
| content | string \| null | 正文（**仅详情/创建/修改响应有**，列表没有） |
| is_deleted | bool | 是否在回收站 |
| is_recommended | bool | 是否推荐 |
| create_at | datetime | 发布时间（超管可 PATCH 修改） |
| view_count | int | 阅读量（详情访问 +1，**不可** PATCH） |
| like_count | int | 点赞数（like 接口 +1，**不可** PATCH） |
| user_id | int | 作者用户 id（超管可 PATCH 改归属） |
| categories | CategoryTree[] | 关联的二级分类 |
| user | UserOut \| null | 作者 |

### ArticleSearchOut（搜索结果）

继承 `ArticleOut` 全部字段，额外增加：

| 字段 | 类型 | 说明 |
|------|------|------|
| content_snippet | string \| null | 正文命中片段（纯文本，已剥 HTML；首尾 `…` 表示截断）；仅标题命中或 `scope=title` 时为 `null` |
| matched_terms | string[] | 去重后的关键词列表，供前端高亮 |
| matched_fields | string[] | 命中字段：`title` / `content` |

### UploadResult

上传接口（`POST /image/`、`POST /document/`）统一响应：

| 字段 | 类型 | 说明 |
|------|------|------|
| filename | string | 原始文件名 |
| slug | string | 文件标识（含扩展名） |
| content_type | string | 上传时的 MIME |
| size_bytes | int | 落盘字节数 |
| url | string | 相对访问地址：图片=预览图，文件=下载地址（前端拼 `BASE`） |
| raw_url | string \| null | 仅图片有值（原图 `?file_type=raw`）；文档为 `null` |

> 批量上传接口 `POST /image/batch/`、`POST /document/batch/` 返回 **`UploadResult[]`**（顺序与请求中 `files` 一致）。

### ImageOut / DocumentOut（结构一致）

| 字段 | 类型 | 说明 |
|------|------|------|
| id | int | 主键 |
| slug | string | 文件标识（含扩展名） |
| raw_filename | string | 原始文件名 |
| mime_type | string | MIME 类型 |
| size_bytes | int | 原始文件大小（字节） |
| user_id | int | 上传者用户 id（对应 `/base/` 用户列表的 `id`） |
| view | int | 浏览量 |
| uploaded_at | datetime | 上传时间 |
| user | UserOut \| null | 上传者；用户不存在时为 `null` |

### PageResponse

| 字段 | 类型 | 说明 |
|------|------|------|
| data | T[] | 当前页数据 |
| total | int | 总记录数 |
| page | int | 当前页码 |
| page_size | int | 每页条数 |
| has_next | bool | 是否有下一页 |
| total_pages | int | 总页数 `ceil(total/page_size)`（`total=0` 时为 0）；尾页跳转传 `page=total_pages` |

---

**`ArticleInfiniteOut`**（`GET /articles/infinite`）：

| 字段 | 类型 | 说明 |
|------|------|------|
| data | `ArticleOut[]` | 本批文章 |
| limit | int | 实际生效的批大小 |
| has_more | bool | 是否还有更多 |
| next_cursor | string \| null | 下一页游标，到底为 `null` |

**`ArticleStatsOut`**（`GET /articles/stats`）：

| 字段 | 类型 | 说明 |
|------|------|------|
| scope | `month` \| `half_month` | 统计口径 |
| label | string | 展示文案 |
| count | int | 命中文章数 |
| start_at / end_at | datetime | 统计窗口 |

**`StorageOut`**（`GET /base/storage`）：

| 字段 | 类型 | 说明 |
|------|------|------|
| total / used / free | int | 磁盘总/已用/剩余（字节） |
| usage_percent | float | 使用率（百分数） |
| uploads_bytes | int | `uploads/` 占用（字节） |

**`OperationLogOut`**（`GET /logs/` 的 `data` 元素）：

| 字段 | 类型 | 说明 |
|------|------|------|
| id | int | 日志 id |
| action | string | 操作类型 |
| object_type / object_id | string | 对象类型 / id |
| object_name | string \| null | 对象展示名 |
| operator_id | int \| null | 操作者 id |
| operator_name | string \| null | 操作者用户名 |
| created_at | string | 发生时间，`YYYY-MM-DD HH:MM:SS`（含时分秒） |
| result | string | `success` / `failed` |
| message | string \| null | 补充信息 |
| client_ip | string \| null | 客户端 IP |
| user_agent | string \| null | User-Agent |

---

## 14. 常见问题 FAQ

**Q：请求 `/articles`（不带尾斜杠）返回 307？**
集合路径必须带尾斜杠：`/articles/`。307 会重定向，部分浏览器对重定向后的 POST/PATCH 请求体处理异常。

**Q：上传图片返回 400「不支持的图片类型「…」」？**
检查文件 part 的 `Content-Type`（`detail` 里「」内即服务端实际收到的值）。某些场景（如手动拼 multipart、旧浏览器）`File.type` 为空，会被判为非法。前端务必用 `FormData.append("file", fileObj)` 让浏览器自动填类型。

**Q：上传进度条一直不动 / 拿不到进度？**
`fetch` 无法读取上传字节进度，必须用 `XMLHttpRequest` 的 `upload.onprogress`（见 [8. 图片模块](#8-图片模块-image) 的 `uploadWithProgress`，图片/文档通用）。注意：
1. 进度只反映**客户端已发送**字节；
2. 发送到 100% 后服务端还要落盘 / 生成 WebP 预览图，需等 Promise resolve 才算完成（可加「处理中」态）；
3. 不要手动设置 `Content-Type: multipart/form-data`，否则丢失 boundary，服务端会 422；
4. 需要取消时用 `AbortController`，服务端会清理半成品。

**Q：上传大文件报 400「文件大小超过限制」？**
图片默认上限 30MB、文档 50MB（服务端 `MAX_IMAGE_SIZE_MB` / `MAX_DOCUMENT_SIZE_MB` 可调）。前端应在选择文件时先用 `file.size` 预检，给出友好提示，避免白传。

**Q：上传报 400「服务器磁盘空间已满」/「无写入权限」/「保存到服务器失败」？**
这是**服务端存储问题**，不是用户文件的问题。前端直接 toast `detail` 即可；磁盘满与权限问题需运维介入（清理 `uploads/` 或修目录权限），用户侧重试通常无效。

**Q：浏览器控制台报 CORS 错误？**
前端源（如 `http://localhost:5173`）必须加入服务端 `.env` 的 `CORS_ORIGINS`（逗号分隔多个），改完需重启服务。

**Q：写接口全部 401？**
确认请求头带了 `Authorization: Bearer <token>`，且 token 未过期（默认 12 小时）。401 后清 token 跳登录。

**Q：文章详情 404 但列表里明明有？**
确认用的是 `slug` 而不是数字 `id`。数字 id 不会解析为文章，一律 404。

**Q：`category_ids` 传了一级分类 id 报 400？**
文章只能挂**二级分类**。先用 `/base/` 的树或 `/categories/` 的扁平列表挑出二级分类（`parent_id != 0`）的 id。

**Q：PATCH 文章传 `"content": null` 是清空还是忽略？**
显式传 `null` = 清空；不传该字段 = 保持不变（服务端按 `exclude_unset` 处理）。

**Q：文章按分类筛选时，选一级分类查不到文章？**
`category_id` 过滤只匹配二级分类的精确关联，不聚合其子分类。前端需把一级分类展开为其子分类 id 集合再查询。

**Q：`user` 字段什么时候是 null？**
文件/文章记录的 `user_id` 对应的用户已被删除时为 `null`（无数据库外键，仅业务关联）。`user_id` 必填无默认，上传接口自动写入当前登录用户；存量历史数据已迁移为 1。

**Q：时间字段解析偏差？**
`create_at` / `uploaded_at` 无时区后缀，是服务器本地时间（`Asia/Shanghai`）。JS 侧 `new Date("2026-10-27T13:01:37.520947")` 按浏览器本地时区解析，跨时区部署时注意。

**Q：搜索接口为什么没有返回高亮 HTML？**
后端只返回纯文本 `title` / `content_snippet` 与去重后的 `matched_terms`，避免富文本拼接导致的 XSS。前端按 `matched_terms` 做大小写不敏感匹配，先转义文本再包 `<mark>`，或用文本节点分段渲染；`matched_fields` 可用于展示「标题命中 / 正文命中」标签。

**Q：带 token 调用搜索，结果会只返回自己的文章吗？**
不会。搜索始终是公开全量（仅排除已删文章），不随调用者收敛；后台管理列表才按身份收敛。搜索接口不解析鉴权，非法/过期 token 也不会导致 `401`。

**Q：搜索多个关键词是 AND 还是 OR？**
按空白拆分为多个词，**词之间 AND**（每个词都必须在所选范围内命中），同一词可在标题或正文命中。`%` / `_` 按字面量匹配，不是 SQL 通配符。

---

## 附：典型对接流程（发布一篇带封面的文章）

```js
// 1. 登录
const { access_token } = await post("/auth/login", { username, password });
localStorage.setItem("token", access_token);

// 2. 拿分类树，选二级分类 id
const { category } = await get("/base/");

// 3. 上传封面图（需要进度条时改用 uploadWithProgress，见图片模块）
const form = new FormData();
form.append("file", coverFile);
const cover = await postForm("/image/", form);
// cover.url 即预览图相对地址，cover.slug 用于文章封面

// 4. 创建文章（user_id 可选：不传归属当前登录用户，传则指定发布主体）
const article = await post("/articles/", {
  title,
  content,
  cover_img_slug: cover.slug,
  is_recommended: false,
  category_ids: [二级分类id],
  // user_id: 1,
});

// 5. 列表展示封面
// <img src={`${BASE}/image/${item.cover_img_slug}`} />  // WebP 预览图
```

其中 `get/post` 为统一封装：自动带 token、统一解析 `detail` 错误、401 跳登录。

---

## 15. 账户头像与运行记录 Excel 导入导出

> 本章为 1.11.0 新增能力：账户头像（`PUT`/`DELETE /users/me/avatar`）与运行记录（`/station-records/`）Excel 导入 / 导出 / 模板。三个 Excel 接口均需登录，可见范围沿用「超管全量、普通用户仅本人」约定。

### 15.1 账户头像

头像不是独立上传接口：先用 `POST /image/` 上传图片拿到 `slug`，再由本接口把该 slug 绑定为头像。服务端在 `user` 表保存 `avatar_slug`（业务关联 `image.slug`，无 DB 外键），`UserOut.avatar_url` 由此派生为 `/image/<avatar_slug>`；`avatar_slug` 为空时 `avatar_url=null`。

| 方法 | 路径 | 请求 | 响应 |
|------|------|------|------|
| PUT | `/users/me/avatar` | `{"avatar_slug": "a1b2c3d4e5f6g7h8.png"}` | `{"avatar_url": "/image/a1b2c3d4e5f6g7h8.png"}` |
| DELETE | `/users/me/avatar` | — | `{"avatar_url": null}` |

**失败**：`401 未提供认证凭据`；`404 图片不存在`；`403 只能使用自己上传的图片作为头像`；`400 头像必须是图片`；`422` body 缺失或 slug 超长。DELETE 幂等，无自定义头像时同样返回 `{"avatar_url": null}`。

**默认头像与裁剪**：未设置头像时前端渲染 **SVG 默认头像**（`src/components/UserAvatar.vue`，取昵称首字，配色与品牌一致），不要传占位图片 URL。前端在上传前用 canvas 做 **1:1 正方形居中裁剪并缩放到 256×256**（行业通用头像尺寸，`src/components/AvatarCropModal.vue` 的 `crop_square`），所以存入的图片本身就是正方形头像；预览与显示统一 `object-fit: cover`。上传成功后同步 `auth` 与 `baseinfo` store，顶栏、个人页、账户管理即时更新。设置 / 清除头像写操作日志（`action=update_account`，`message=设置头像`/`清除头像`），日志失败不影响主响应。

```js
// 前端顺序：裁剪 → 上传 → 绑定
const blob = await crop_square(img, file.type);          // 256×256 正方形
const form = new FormData(); form.append("file", blob, "avatar.png");
const { slug } = await postForm("/image/", form);
const { avatar_url } = await put("/users/me/avatar", { avatar_slug: slug });
// 删除头像：await del("/users/me/avatar")
```

> `user.avatar_slug` 列由启动时 `create_all` 在建全新库时自动创建；`create_all` 不改已有表结构，老库缺列需手动补 DDL——历史版本的一次性升级脚本已清理，需要时从 git 历史取回。

### 15.2 运行记录 Excel 模板 / 导出 / 导入

| 方法 | 路径 | 说明 | 响应 |
|------|------|------|------|
| GET | `/station-records/template` | 下载导入模板（表头 + 示例行，运行小时列注明自动计算） | `运行记录导入模板.xlsx` |
| GET | `/station-records/export` | 按当前筛选条件导出 | `运行记录-YYYYMMDD.xlsx` |
| POST | `/station-records/import` | `multipart/form-data`，字段名 `file` | `StationRecordImportOut` |

导出与模板均为 `.xlsx` 二进制流（`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`），`Content-Disposition: attachment; filename*=UTF-8''<urlencoded 中文名>`；**下载需走携带 JWT 的 Blob 请求**（`responseType: "blob"`），不能用 `<a href>` 直接打开。导出筛选参数与列表接口一致：`station_name`、`run_status`、`start_date`、`end_date`；可见范围服务端收敛（`created_by=visible_user_id(current_user)`），超管全量、普通用户仅本人填报的记录。

导入文件上限 `MAX_IMPORT_FILE_SIZE_MB`（默认 10MB）、数据行数上限 **10000**，导出上限同为 **10000** 行。合法行批量入库、失败行逐行报告且不中断整批；DB 级异常整批回滚。`created_by` 固定为导入者，`run_hours` 由服务端按开始/结束时间计算（模板中该列仅供说明，导入时不读取）。

**表头（13 列，导出与模板一致，缺必填列会被拒绝）**：

```
泵站名称 | 开始时间 | 结束时间 | 运行小时 | 进水池水位(米) | 出水池水位(米) | 净扬程(米)
电压(V) | 电流(A) | 机温(℃) | 水泵流量(m³/s) | 运行情况 | 值班人员
```

**响应示例**：

```json
{"imported": 2, "errors": [{"row": 4, "reason": "结束时间必须晚于开始时间"}]}
```

`row` 为 Excel 行号（表头第 1 行，数据从第 2 行起）；`errors` 为空数组表示全部成功。

**常见失败**（统一 `{"detail": "..."}`，400）：`文件为空`；`文件大小超过 10MB 上限`；`无效的 Excel 文件，请使用 .xlsx 格式模板`；`Excel 文件没有表头行`；`表头缺少必填列：…`；`导入数据超过 10000 条上限，请分批导入`；`导出数据超过 10000 条上限，请缩小筛选范围后重试`。行级原因（`errors[].reason`）如 `泵站名称不能为空`、`运行情况不能为空`、`值班人员不能为空`、`无效的泵站名称`、`{列名}格式无效`/`{列名}不能为空`/`{列名}必须为数字`、`结束时间必须晚于开始时间`。未登录 401；非 `.xlsx` 文件按内容校验而非仅看后缀。

导入 / 导出写操作日志（`object_type=station_record`，`action=import`/`export`，`object_name` 为文件名 /「运行记录导入」/「导出运行记录 N 条」），可经 `GET /logs/` 追溯；日志失败不影响主操作。

