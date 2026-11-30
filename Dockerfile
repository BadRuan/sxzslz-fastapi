FROM docker.1ms.run/library/python:3.12-slim
ENV TZ=Asia/Shanghai
# 构建期屏蔽宿主代理：podman/buildah 会把宿主 http(s)_proxy 传进构建步骤，
# 宿主代理（如 127.0.0.1:1081）在容器网络里不可达会导致 pip Connection refused。
# 本镜像直连华为云 PyPI 镜像，无需代理；空值即直连。
ENV http_proxy= https_proxy= all_proxy= no_proxy= \
    HTTP_PROXY= HTTPS_PROXY= ALL_PROXY= NO_PROXY=
WORKDIR /app
COPY . /app
RUN pip install --no-cache-dir  --trusted-host mirrors.huaweicloud.com -i https://mirrors.huaweicloud.com/repository/pypi/simple   -r requirements.txt
VOLUME ["/app/uploads"]
EXPOSE 8088
CMD ["python", "main.py"]
