# 基础镜像锁 digest（镜像仓库 docker.1ms.run 上的 OCI index digest，2026-12-08 解析）
FROM docker.1ms.run/library/python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ENV TZ=Asia/Shanghai
# 构建期屏蔽宿主代理：podman/buildah 会把宿主 http(s)_proxy 传进构建步骤，
# 宿主代理（如 127.0.0.1:1081）在容器网络里不可达会导致 pip Connection refused。
# 本镜像直连华为云 PyPI 镜像，无需代理；空值即直连。
ENV http_proxy= https_proxy= all_proxy= no_proxy= \
    HTTP_PROXY= HTTPS_PROXY= ALL_PROXY= NO_PROXY=
WORKDIR /app
# 非 root 运行：UID/GID 1000 与宿主常用用户对齐，bind mount 的 uploads 目录才能读写。
RUN groupadd --gid 1000 appuser \
 && useradd --uid 1000 --gid 1000 --create-home --shell /usr/sbin/nologin appuser
# 依赖层与代码层解耦：先只 COPY requirements.txt 装依赖，再 COPY 源码。
# 原顺序（COPY . 在 pip install 前）任何源码字节变化都会击穿缓存、重装 177 个包。
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir  --trusted-host mirrors.huaweicloud.com -i https://mirrors.huaweicloud.com/repository/pypi/simple   -r /tmp/requirements.txt
COPY --chown=appuser:appuser . /app
# uploads 单独 chown；不再 chown -R /app（原后置递归 chown 会在 podman 下把整层复制一遍）。
# site-packages 归 root 但 world-readable，appuser 只需读。
RUN mkdir -p /app/uploads \
 && chown appuser:appuser /app/uploads
VOLUME ["/app/uploads"]
EXPOSE 8088
USER appuser
# 就绪探测走 /openapi.json：路由表加载完成才 200，比端口探测更能反映真实可用性。
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8088/openapi.json', timeout=3)"]
CMD ["python", "main.py"]
