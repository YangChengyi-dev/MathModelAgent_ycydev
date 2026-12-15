# syntax=docker/dockerfile:1

# ---------- 依赖层：只装依赖，最大化缓存 ----------
FROM node:20-alpine AS deps
WORKDIR /app
# 与 package.json 的 packageManager 保持一致
RUN npm install -g pnpm@10.6.3
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

# ---------- 构建层：pnpm build -> dist ----------
FROM deps AS build
COPY . .
RUN pnpm run build

# ---------- 开发层：vite dev server（HMR），供 docker-compose.yml 使用 ----------
FROM deps AS dev
COPY . .
EXPOSE 5173
# --host 0.0.0.0 让局域网/容器外可访问；HMR 依赖挂载的源码卷
CMD ["pnpm", "run", "dev", "--host", "0.0.0.0", "--port", "5173"]

# ---------- 生产层（默认目标）：nginx 单端口同源反代 ----------
FROM nginx:1.27-alpine AS prod
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
