# 部署与跨设备访问

本文覆盖三种形态：单机生产（nginx 同源反代）、Docker 开发模式（热更新）、纯本地开发。
三种形态都基于同一套相对路径约定：前端请求 `/api`、`/static`，WebSocket 连 `/ws`，
由 nginx 或 vite dev proxy 转发到后端，浏览器不需要知道后端地址。

| 形态 | 启动方式 | 访问地址 | 特点 |
| --- | --- | --- | --- |
| 单机生产 | `docker compose -f docker-compose.prod.yml up -d --build` | `http://<主机IP>/`（默认 80） | 单端口同源反代，前端为构建产物，后端不对外暴露 |
| Docker 开发 | `docker compose up -d` | `http://<主机IP>:5173/` | 源码挂载 + vite dev HMR，后端 8000 也对宿主机开放 |
| 纯本地开发 | `uvicorn ...` + `pnpm run dev` | `http://localhost:5173/` | 无需 docker，需要本机 Python 3.12 / Node 20 / Redis |

---

## 一、单机生产部署（docker compose + nginx）

### 1. 准备配置

```bash
cp backend/.env.dev.example backend/.env.dev
```

编辑 `backend/.env.dev`，至少填好四组模型的 `*_API_KEY` / `*_MODEL`（可选 `*_BASE_URL`）。

同源部署下这几项**保持默认即可**：

| 变量 | 生产同源部署取值 | 说明 |
| --- | --- | --- |
| `SERVER_HOST` | 留空 | 图片输出 `/static/...` 相对地址 |
| `CORS_ALLOW_ORIGINS` | 可保持默认 | 同源请求不触发 CORS |
| `REDIS_URL` | `redis://localhost:6379/0` | compose 会用 `redis://redis:6379/0` 覆盖，无需改 |

前端不需要 `.env.development`：构建产物默认走 `/api` 与 `location.host` 推导的 `/ws`。

### 2. 启动

```bash
docker compose -f docker-compose.prod.yml up -d --build
```

端口：默认发布 `80`，如 80 被占用或需要非特权端口：

```bash
FRONTEND_PORT=8080 docker compose -f docker-compose.prod.yml up -d --build
```

### 3. 访问

- 前端界面 / 全部 API / WebSocket / 任务产物：`http://<主机IP>/`（或 `http://<主机IP>:8080/`）
- 具体路径：
  - 页面：`/`、`/task/<task_id>`（SPA history fallback）
  - API：`/api/...`，例如 `/api/writer_seque`、`/api/config`、`POST /api/modeling`
  - 产物：`/static/<task_id>/notebook.ipynb`、`/static/<task_id>/res.md`、`/static/<task_id>/*.png`
  - WebSocket：`ws://<主机IP>/ws/task/<task_id>`
  - 健康检查：`/healthz`

nginx 规则见 [frontend/nginx.conf](../frontend/nginx.conf)：`/api/` 去掉前缀转发，`/ws/` 带
`Upgrade`/`Connection` 透传，`/static/` 原样转发，`client_max_body_size 200m`。

### 4. 常用运维命令

```bash
docker compose -f docker-compose.prod.yml ps          # 状态与健康检查
docker compose -f docker-compose.prod.yml logs -f backend
docker compose -f docker-compose.prod.yml restart backend
docker compose -f docker-compose.prod.yml down        # 停止（保留 redis 数据卷）
```

任务产物落在宿主机 `backend/project/work_dir/<task_id>/`（compose 已挂载持久化）。

---

## 二、Docker 开发模式（保留热更新）

```bash
cp backend/.env.dev.example backend/.env.dev
docker compose up -d          # 前端 5173 / 后端 8000 / redis 6379
```

- 前端镜像使用 `target: dev`（vite dev server），`./frontend` 挂载进容器，改代码即 HMR。
- `frontend/.env.development` 变为**可选**：不存在不再导致 `docker compose up` 失败；
  需要自定义时 `cp frontend/.env.example frontend/.env.development`。
- 容器内 dev proxy 目标由 compose 注入 `VITE_DEV_BACKEND_URL=http://backend:8000`，
  浏览器只访问 `:5173`，不直接连后端。
- 启动顺序：redis 健康 -> 后端健康 -> 前端健康（三者都有 healthcheck）。

---

## 三、纯本地开发（不用 docker）

```bash
# 1) Redis（任选：本机 redis-server 或 docker run -d -p 6379:6379 redis:alpine）

# 2) 后端
cd backend
cp .env.dev.example .env.dev          # 填模型 key
uv sync --python 3.12
ENV=DEV uv run --python 3.12 uvicorn app.main:app --host 0.0.0.0 --port 8000 \
  --ws-ping-interval 60 --ws-ping-timeout 120 --reload

# 3) 前端
cd frontend
cp .env.example .env.development      # 默认相对路径即可
pnpm install
pnpm run dev                          # dev server 已监听所有网卡
```

vite dev proxy 默认把 `/api`、`/static`、`/ws` 转发到 `http://localhost:8000`，
可用 `VITE_DEV_BACKEND_URL` 改成其他后端地址。

---

## 四、环境变量清单

### 后端 `backend/.env.dev`

| 变量 | 默认/示例 | 说明 |
| --- | --- | --- |
| `ENV` | `DEV` | 环境标识（compose 显式注入） |
| `COORDINATOR_API_KEY` / `_MODEL` / `_BASE_URL` | 必填 | 协调手模型 |
| `MODELER_API_KEY` / `_MODEL` / `_BASE_URL` | 必填 | 建模手模型 |
| `CODER_API_KEY` / `_MODEL` / `_BASE_URL` | 必填 | 代码手模型 |
| `WRITER_API_KEY` / `_MODEL` / `_BASE_URL` | 必填 | 论文手模型 |
| `DEFAULT_API_KEY` / `_MODEL` / `_BASE_URL` | 必填 | 兜底模型 |
| `MAX_CHAT_TURNS` | `60` | 单 agent 最大对话轮次 |
| `MAX_RETRIES` | `5` | 反思重试次数 |
| `REDIS_URL` | 本机 `redis://localhost:6379/0`；容器内 `redis://redis:6379/0` | compose 已覆盖 |
| `REDIS_MAX_CONNECTIONS` | `20` | 连接池大小 |
| `CORS_ALLOW_ORIGINS` | `http://localhost:5173,http://localhost:3000` | 逗号分隔；同源部署不生效也无妨 |
| `SERVER_HOST` | 留空 | 留空输出 `/static` 相对地址；跨域直连时填 `http://<主机>:8000` |
| `DOCX_REFERENCE_DOC` | 空 | Word 官方模板路径（pypandoc `--reference-doc`），空或缺失用默认样式 |
| `EXPORT_FORMATS` | `md,docx` | 成稿导出格式，逗号分隔：`md` / `docx` / `tex` / `pdf`；`pdf` 自动带 `tex` |
| `LATEX_TEMPLATE` | 空 | 官方 LaTeX 模板路径（pandoc `--template`），空或缺失用默认 ctexart |
| `LATEX_ENGINE` / `LATEX_TIMEOUT` | `xelatex` / `120` | PDF 编译引擎与超时（秒），引擎缺失自动跳过 PDF |
| `VISION_MODEL` / `VISION_API_KEY` / `VISION_BASE_URL` | `qwen-vl-plus` / 空 / DashScope 兼容地址 | 视觉模型；`VISION_API_KEY` 留空即未配置，题目图片走人工说明回退 |
| `VISION_MAX_IMAGES` / `VISION_MAX_RETRIES` / `VISION_TIMEOUT` | `8` / `2` / `120` | 单任务图片上限 / 单图失败重试次数 / 单次调用超时（秒） |
| `PRICE_PROMPT_PER_1K` / `PRICE_COMPLETION_PER_1K` | `0` / `0` | 每 1K token 单价，用于轨迹与 `usage.json` 的成本估算；都留 0 只统计 token |
| `HEALTHZ_REDIS_TIMEOUT` | `2` | `GET /healthz` 探测 Redis 的超时（秒） |
| `OPENALEX_EMAIL` | 空 | 文献检索用邮箱 |
| `LOG_LEVEL` / `DEBUG` | `DEBUG` / `true` | 日志级别 / 调试 |
| `E2B_API_KEY` | 空 | 留空使用本地 Jupyter 解释器 |

### 前端

构建期（`VITE_*` 在 `pnpm run build` 时固化）：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `VITE_API_BASE_URL` | `/api` | 同源反代；仅跨域直连时填绝对地址 |
| `VITE_WS_URL` | 空 | 空则用 `ws(s)://<当前主机>/ws`；显式填写要带 `/ws` 前缀 |
| `VITE_DEV_BACKEND_URL` | `http://localhost:8000` | 仅 vite dev proxy 使用，compose 开发模式覆盖为 `http://backend:8000` |

生产镜像不读取 `.env.development`；如需自定义 API 地址，用构建参数或改 compose 的 build args。

---

## 五、局域网 / 公网访问

### 局域网（同网段其他设备）

1. 生产：`docker compose -f docker-compose.prod.yml up -d --build`，其他设备访问
   `http://<主机局域网IP>/`。只需放行一个端口（默认 80）。
2. 开发：docker 开发模式访问 `http://<主机IP>:5173/`；纯本地 `pnpm run dev` 已监听所有网卡，
   同样可用 `http://<主机IP>:5173/`。
3. 后端不需要额外配置：前端走同源相对路径，浏览器不会直接请求 `8000`。
4. 若确实要浏览器直连后端（跨域），才需要：
   - 后端 `CORS_ALLOW_ORIGINS=http://<主机IP>:5173`
   - 后端 `SERVER_HOST=http://<主机IP>:8000`（让图片输出绝对地址）
   - 前端 `VITE_API_BASE_URL=http://<主机IP>:8000`、`VITE_WS_URL=ws://<主机IP>:8000/ws`

### 公网

1. 建议在前面再加一层带 TLS 的入口（云负载均衡或宿主机 nginx），转发到本 compose 的前端端口；
   `X-Forwarded-Proto` 已由镜像内 nginx 透传，后端生成的链接为相对路径，不受协议影响。
2. 页面用 HTTPS 时，WebSocket 会自动升级为 `wss://`（前端按 `location.protocol` 推导）。
3. 安全注意：`CORS_ALLOW_ORIGINS` 不要填 `*`；任务接口无鉴权，公网暴露前建议加访问控制。
4. 上传体积上限 200MB（`frontend/nginx.conf` 的 `client_max_body_size`），超过会返回 413。

---

## 六、LaTeX / PDF 导出

默认只产出 `res.md` + `res.docx`，与改造前一致。需要 LaTeX 时在 `backend/.env.dev` 增加：

```bash
EXPORT_FORMATS=md,docx,tex        # 生成 res.tex（ctexart）
# EXPORT_FORMATS=md,docx,tex,pdf  # 同时用 xelatex 编译 res.pdf
```

产物落在 `backend/project/work_dir/<task_id>/`，通过 `/static/<task_id>/res.tex` 访问，也可查
`GET /exports?task_id=<task_id>` 看各格式状态（`generated` / `failed` / `skipped` 与原因）。

### 1. PDF 编译依赖（可选）

`res.pdf` 需要宿主机或后端容器内有 xelatex 与 ctex：

```bash
# Debian / Ubuntu
apt-get install texlive-xetex texlive-lang-chinese
# macOS
brew install --cask mactex
# 验证
xelatex --version && kpsewhich ctexart.cls
```

没有安装时导出不会失败：`tex` 照常生成，`pdf` 状态为 `skipped`，`warnings` 里给出上面的安装提示。
后端镜像不预装 TeX（体积过大），如需容器内编译请自行在镜像中叠加 TeX Live。

### 2. 官方模板接入（模板不入库）

- LaTeX：把官方 `.tex` 模板放到仓库外，例如 `/data/templates/official.tex`，配置
  `LATEX_TEMPLATE=/data/templates/official.tex`（作为 pypandoc `--template`）；文件缺失或未配置时
  回退 pandoc 默认 ctexart 并记 warning。
- Word：同理用 `DOCX_REFERENCE_DOC` 指向官方 `.docx` 模板（`--reference-doc`）。
- 模板需要包含 pandoc 变量占位（`$body$`、`$title$` 等）才能被正确套用；直接使用竞赛官方空白模板时，
  建议先用 `pandoc -o template.tex --print-default-template=latex` 对照补齐占位。

---

## 七、常见错误

### 1. 后端连不上 Redis

现象：
- 启动日志出现 `Redis 连接自检失败: ... Connection refused`（后端仍会启动，但任务消息/WebSocket 不可用）
- 提交任务后页面一直无进度，`/task/<id>` 的 WS 直接断开（后端返回 1008 Task not found 或 500）

排查：
- 容器内：`REDIS_URL` 必须是 `redis://redis:6379/0`（compose 服务名），**不能**是 `localhost`。
  `docker-compose*.yml` 已用 `environment` 覆盖，若自行改过 compose 请确认这一项。
- 宿主机：确认 redis 在跑 `redis-cli ping` -> `PONG`；端口 6379 未被占用。
- `docker compose -f docker-compose.prod.yml ps` 看 redis 是否 `healthy`。

### 2. CORS 报错（浏览器控制台 `blocked by CORS policy`）

- 同源部署（`/`、`:5173` 经代理）不应出现；出现说明前端绕过了代理直连后端，
  检查是否把 `VITE_API_BASE_URL` 写成了后端绝对地址。
- 跨域直连：把页面来源加入 `CORS_ALLOW_ORIGINS`（要含协议+端口，逗号分隔），重启后端。
- 注意：`CORS_ALLOW_ORIGINS=*` 与 `allow_credentials=True` 组合在浏览器侧不被允许，
  需要明确列出来源。

### 3. WebSocket 连不上 / 频繁断连

- 检查 nginx 是否透传 Upgrade：`location /ws/` 需要
  `proxy_set_header Upgrade $http_upgrade; proxy_set_header Connection $connection_upgrade;`
  （镜像内配置已包含；自建反代要照抄）。
- 反向代理的读超时太短会被断开：本项目给 `/ws/` 设了 `proxy_read_timeout 3600s`，
  后端启动参数也带 `--ws-ping-interval 60 --ws-ping-timeout 120`。
- 现象为 403/400：vite dev server 可能因 `Host` 头校验拒绝，改用 IP 访问或配置
  `server.allowedHosts`；生产走 nginx 不受此限。
- 现象为 `1008 Task not found`：任务 ID 不在 Redis（后端重启或 Redis 换过数据卷），
  重新提交任务即可。

### 4. 首页正常但接口 404

- 说明 `/api` 没有转发到后端。检查 nginx 的 `location /api/` 是否为 `proxy_pass http://mma_backend/;`
  （末尾斜杠代表去掉 `/api` 前缀）。
- 也确认后端确实监听 8000 且 `http://backend:8000/` 可达（compose 内服务名）。

### 5. 论文里的图片 404

- 图片地址应为 `/static/<task_id>/<文件名>`；若出现绝对地址且主机名不对，
  把 `SERVER_HOST` 改回留空（同源相对路径）。
- 确认产物仍在 `backend/project/work_dir/<task_id>/`（compose 已挂载持久化）。
- `images.json` 记录了每个章节的图名/图题，可用来核对论文中引用的文件名。

---

## 八、部署后自检清单

```bash
# 单机生产（默认 80，若改了 FRONTEND_PORT 请替换）
curl -I http://127.0.0.1/                      # 200 + index.html
curl -s http://127.0.0.1/healthz               # ok
curl -s http://127.0.0.1/api/writer_seque      # 返回章节列表 JSON
curl -sI http://127.0.0.1/api/config           # 200，且不含任何 API Key
curl -I http://127.0.0.1/task/any-id           # 200，SPA fallback 回 index.html

# WebSocket 握手（需要真实 task_id，否则会先 101 再被后端关闭）
curl -i -m 5 -H "Connection: Upgrade" -H "Upgrade: websocket" \
  -H "Sec-WebSocket-Version: 13" -H "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==" \
  http://127.0.0.1/ws/task/<task_id>
```

提交一个建模任务后，`/static/<task_id>/notebook.ipynb` 与 `res.md` 应可下载，
浏览器不再出现任何 `localhost:8000` 请求。
