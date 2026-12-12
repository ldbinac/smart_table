# ============================================
# SmartTable 统一 Docker 镜像
# 包含 前端(Vue.js) + 后端(Flask) + Redis 的完整生产环境镜像
# 基于 Nginx + Eventlet WSGI Server + Supervisor 进程管理
# ============================================

# 基础镜像可由构建脚本覆盖 (--build-arg): 国内网络下 buildx 容器拉 Docker Hub
# 不稳定, build_docker.py 会将基础镜像经阿里云 ACR 中转后传入, 无中转时使用官方名
ARG NODE_IMAGE=node:22-alpine
ARG PYTHON_IMAGE=python:3.11-slim

# ============================================
# 阶段 1: 构建前端
# ============================================
FROM ${NODE_IMAGE} AS frontend-builder

WORKDIR /app/frontend

# 接收版本号（由 build_docker.py 通过 --build-arg 传入，Dockerfile 阶段 1 生成 dist/version.json）
ARG APP_VERSION=1.6.12.1
ARG BUILD_TIME=2026-11-23T00:00:00Z

# 启用 corepack 以使用 pnpm
# 国内网络直连 registry.npmjs.org 不稳定, corepack 与 pnpm 统一走 npmmirror
ENV COREPACK_NPM_REGISTRY=https://registry.npmmirror.com
RUN corepack enable && corepack prepare pnpm@latest --activate

# 复制 pnpm 相关文件（利用 Docker 缓存层）
COPY smart-table/package.json smart-table/pnpm-lock.yaml smart-table/pnpm-workspace.yaml ./

# 安装全部依赖（包含 devDependencies；开启 CI 模式避免 TTY 交互）
ENV CI=true
RUN pnpm install --frozen-lockfile --registry=https://registry.npmmirror.com && pnpm store prune

# 复制前端源代码
COPY smart-table/ ./

# 构建前端（跳过 prepare 钩子中的 husky 与类型检查，Docker 中不需要）
# APP_VERSION / BUILD_TIME 由 ARG 注入，Vite 插件会据此生成 dist/version.json
ENV HUSKY=0 \
    CI=true \
    APP_VERSION=${APP_VERSION} \
    BUILD_TIME=${BUILD_TIME}
RUN pnpm exec vite build

# ============================================
# 阶段 2: 构建后端 Python 依赖 + 安装 PyArmor
# ============================================
FROM ${PYTHON_IMAGE} AS backend-builder

WORKDIR /app

# 配置国内 Debian 镜像源加速
RUN sed -i 's|http://deb.debian.org|https://mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list.d/debian.sources 2>/dev/null || true && \
    sed -i 's|http://security.debian.org|https://mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list.d/debian.sources 2>/dev/null || true && \
    sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list 2>/dev/null || true && \
    sed -i 's|security.debian.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list 2>/dev/null || true

# 安装编译依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    libpango-1.0-0 \
    libpangoft2-1.0-0 \
    libpangocairo-1.0-0 \
    && rm -rf /var/lib/apt/lists/*

# 复制 requirements 文件
COPY smarttable-backend/requirements.txt ./

# 安装 Python 依赖 + PyArmor（用于容器内源码加密）
RUN pip install --no-cache-dir --user -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt && \
    pip install --no-cache-dir --user -i https://pypi.tuna.tsinghua.edu.cn/simple pyarmor

# ============================================
# 阶段 3: 生产运行环境
# ============================================
FROM ${PYTHON_IMAGE}

# 构建参数（build_docker.py 会传入 BUILD_VERSION / BUILD_DATE；
# 默认值与 version.json 当前版本保持一致）
ARG BUILD_VERSION=1.6.6
ARG BUILD_DATE=unknown

LABEL maintainer="SmartTable Team" \
      version="${BUILD_VERSION}" \
      org.opencontainers.image.version="${BUILD_VERSION}" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      description="SmartTable - 智能表格应用"

# 设置环境变量
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FLASK_APP=run.py \
    FLASK_ENV=production \
    FLASK_DEBUG=false \
    DOCKER_ENV=true \
    PATH=/root/.local/bin:$PATH \
    TZ=Asia/Shanghai

# 配置国内 Debian 镜像源加速
RUN sed -i 's|http://deb.debian.org|https://mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list.d/debian.sources 2>/dev/null || true && \
    sed -i 's|http://security.debian.org|https://mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list.d/debian.sources 2>/dev/null || true && \
    sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list 2>/dev/null || true && \
    sed -i 's|security.debian.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list 2>/dev/null || true

# 安装运行时依赖
# libpango/libpangocairo：WeasyPrint（PDF 导出）运行时必需的系统库
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    libpango-1.0-0 \
    libpangoft2-1.0-0 \
    libpangocairo-1.0-0 \
    nginx \
    curl \
    supervisor \
    redis-server \
    ca-certificates \
    gettext-base \
    fonts-liberation \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

# 设置工作目录
WORKDIR /app

# 从后端构建阶段复制 Python 依赖
COPY --from=backend-builder /root/.local /root/.local

# 复制后端代码
COPY smarttable-backend/ ./

# 默认启动配置（参照 build.py 的 config/.env 优先、.env.example 回退逻辑）：
# 将 .env.example 内置为 /app/.env，避免裸容器启动缺少参数报错。
# 优先级：docker run -e 注入 > /config/.env（挂载） > /app/.env（本默认配置）
# 注意：.env.example 的 FLASK_ENV=development 不会生效——run.py 以 override=False 加载，
#       Dockerfile ENV FLASK_ENV=production 已注入进程环境，优先于文件值
COPY smarttable-backend/.env.example /app/.env

# 复制宿主版本信息（插件引擎兼容校验 engines.smarttable 需要）
COPY version.json /app/version.json

# 创建必要的运行目录
RUN mkdir -p /app/uploads/attachments /app/uploads/thumbnails /app/logs /data/redis /var/log/supervisor

# 从前端构建阶段复制前端构建产物
COPY --from=frontend-builder /app/frontend/dist /app/static

# 复制 Nginx 配置
COPY docker/nginx/nginx.conf /etc/nginx/nginx.conf

# 复制 Supervisor 配置
COPY docker/supervisor/supervisord.conf /etc/supervisor/conf.d/supervisord.conf

# 复制 Redis 配置
COPY docker/redis/redis.conf /etc/redis/redis.conf

# 复制容器入口脚本
COPY docker/server_runner.py /app/docker/server_runner.py
COPY docker/entrypoint.sh /entrypoint.sh

# 源码保护策略（容器内 PyArmor 加密）：
# PyArmor 9.3.0 trial 版在 Docker 容器（Python 3.11 + Debian）
# 内执行加密。以下 9 个大文件（routes/ 单文件 > 32KB）超出 trial 单文件
# 大小上限无法加密，但仍按明文保留；其余 300+ 业务逻辑文件全部加密。
# 对比"完全不加密"，可有效防御通过解压镜像直接读取源码的攻击。
# 注意：PyArmor 的 --exclude pattern 匹配相对于 package 根的内部路径，
# 所以写 */admin.py 而不是 */app/routes/admin.py。
ARG PYARMOR_EXCLUDES="*/tests/* */test_*.py */__pycache__/* */.venv/* */venv/*"
# 以下 9 个大文件（单文件 > 32KB）PyArmor trial 版无法加密，保持明文
ARG PYARMOR_BIGFILES_EXCL="*/admin.py */auth.py */approval_flows.py */import_export.py */plugins.py */records.py */views.py */workflows.py *_swagger_spec.py"

RUN echo "=== PyArmor 加密 app/ 包 ===" && \
    # 先备份被排除的 9 个大文件（>32KB，trial 版无法加密）
    mkdir -p /tmp/bigfiles && \
    for f in \
        app/routes/admin.py \
        app/routes/auth.py \
        app/routes/approval_flows.py \
        app/routes/import_export.py \
        app/routes/plugins.py \
        app/routes/records.py \
        app/routes/views.py \
        app/routes/workflows.py \
        app/init_app/_swagger_spec.py \
    ; do \
        if [ -f "$f" ]; then \
            mkdir -p "/tmp/bigfiles/$(dirname "$f")" && \
            cp "$f" "/tmp/bigfiles/$f"; \
        fi; \
    done && \
    echo "  已备份 9 个大文件到 /tmp/bigfiles" && \
    PYARMOR_OPTS="gen -O /tmp/pyarmor_out -r --obf-code 1" && \
    for pat in ${PYARMOR_EXCLUDES} ${PYARMOR_BIGFILES_EXCL}; do \
        PYARMOR_OPTS="$PYARMOR_OPTS --exclude $pat"; \
    done && \
    PYARMOR_OPTS="$PYARMOR_OPTS app/ run.py" && \
    echo "  加密命令: pyarmor $PYARMOR_OPTS" && \
    pyarmor $PYARMOR_OPTS 2>&1 && \
    if [ ! -d /tmp/pyarmor_out/app ]; then \
        echo "  ❌ 加密产物缺失 /tmp/pyarmor_out/app，构建失败"; \
        exit 1; \
    fi && \
    echo "=== 替换原始源码为加密产物 ===" && \
    rm -rf app/ && \
    cp -r /tmp/pyarmor_out/app ./app && \
    if [ -f /tmp/pyarmor_out/run.py ]; then \
        cp /tmp/pyarmor_out/run.py ./run.py; \
    fi && \
    if [ -d /tmp/pyarmor_out/pyarmor_runtime_000000 ]; then \
        cp -r /tmp/pyarmor_out/pyarmor_runtime_000000 .; \
    fi && \
    rm -rf /tmp/pyarmor_out && \
    # 把 9 个被排除的大文件复制回原位
    for f in \
        app/routes/admin.py \
        app/routes/auth.py \
        app/routes/approval_flows.py \
        app/routes/import_export.py \
        app/routes/plugins.py \
        app/routes/records.py \
        app/routes/views.py \
        app/routes/workflows.py \
        app/init_app/_swagger_spec.py \
    ; do \
        if [ -f "/tmp/bigfiles/$f" ]; then \
            mkdir -p "$(dirname "$f")" && \
            cp "/tmp/bigfiles/$f" "$f"; \
        fi; \
    done && \
    rm -rf /tmp/bigfiles && \
    echo "  ✅ 加密产物就位（含 9 个明文大文件）" && \
    find app/ migrations/ docker/ -type d -name '__pycache__' -prune -exec rm -rf {} + && \
    find /app -type f \( -name '*.db' -o -name '*.sqlite' -o -name '*.sqlite3' \
        -o -name '*.pem' -o -name '*.key' -o -name '*.p12' -o -name '*.pfx' \
        -o -name '*.log' \) -delete && \
    find /app -type d -empty -name '__pycache__' -delete && \
    echo "=== 镜像验证 ===" && \
    python -c "import sys; sys.path.insert(0, '/app'); \
from app import create_app; app = create_app(); \
print(f'OK: {len(list(app.blueprints))} blueprints')"

# 修复 Windows CRLF 换行符问题，并设置权限
RUN sed -i 's/\r$//' /entrypoint.sh /etc/nginx/nginx.conf /etc/supervisor/conf.d/supervisord.conf /etc/redis/redis.conf && \
    chmod +x /entrypoint.sh && \
    chown -R www-data:www-data /app/static /app/uploads && \
    chmod -R 755 /app/uploads

# 暴露端口
EXPOSE 80

# 健康检查
HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:80/api/health || exit 1

# 使用入口脚本启动
ENTRYPOINT ["/entrypoint.sh"]