# MathModelAgent 团队协作文档

> 面向数学、经济、后端、前端混合背景成员。  
> 版本：存量改造启动版　|　适用仓库：`MathModelAgent_ycydev`（默认分支 `main`）  
> 说明：本文档先读仓库再撰写，路径与行为均来自当前代码；文中的“现状”只代表本次盘点结果，不代表对任何成员的评价。

---

## 0. 怎么读这份文档

| 你的背景 | 建议先读 | 你可以先跳过 |
| --- | --- | --- |
| 数学 / 经济 | 第 1 节、第 2.4 节、第 4 节术语表 | 第 2.2 节的框架细节、第 3 节部署命令 |
| 后端 | 第 2 节全部、第 3 节、第 6 节 | 第 4 节中你已经熟悉的工程术语 |
| 前端 | 第 2.3、2.6、2.7 节、第 3.2 节 | 第 2.2 节的 Agent 内部实现 |
| 新加入的同学 | 第 1 节 → 第 4 节 → 第 5 节 | 第 6 节的路线细节 |

一句话版本：**这是一个“输入题目 + 数据，自动拆题、建模、写代码执行、写论文”的多智能体流水线；前端看进度，后端跑 Agent，Redis 传消息，产物落在任务目录里。**

---

## 1. 项目背景与目标

### 1.1 项目定位

MathModelAgent 是数学建模全自动多智能体系统：

- **输入**：一道完整的数学建模题目（可附 `.csv` / `.xlsx` 数据）。
- **过程**：自动拆题 → 建立模型 → 编写并执行 Python 代码 → 根据代码结果撰写论文。
- **输出**：一份结构完整、带图表与参考文献、可直接提交的建模论文（`res.md`，并转换出 `res.docx`），以及可复盘的 `notebook.ipynb`。

系统不训练模型，也不提供账号与权限后台；它做的是**编排**：把大模型、代码解释器、文献检索和模板串成一条可运行的流水线。

### 1.2 三年前的起点与五个停滞点

项目最早基于当时的 **DeepSeek V2** 起步。受限于当时的模型能力与工程条件，在五个问题上停下来：

| # | 停滞点 | 当年的典型表现 | 对本轮改造的含义 |
| --- | --- | --- | --- |
| 1 | 图像处理 | 代码能画图，但模型“看不懂”图；论文里的图片引用也容易错位 | 需要把“生成图 → 理解图 → 正确引用图”拆成可验证的小链路 |
| 2 | 云端部署 | 本地能跑，换一台机器/进容器就遇到 Redis、端口、文件挂载问题 | 部署要可复制，配置要显式，启动问题要能快速定位 |
| 3 | 跨角色沟通 | 四个 Agent 各写各的，交接靠长 Prompt，出错后难定位是谁的问题 | 需要明确的 A2A 数据契约、消息类型与可观测性 |
| 4 | LaTeX 配置成本 | 为了排版引入 LaTeX 模板，环境重、公式与中文容易出问题 | 先走 Markdown 模板 + DOCX 导出，降低参与门槛 |
| 5 | 版本管理 | 改动混在一起，回滚困难，新成员不敢动 | 确立“完成一个组件就提交一次”的最小纪律 |

### 1.3 本轮目标与非目标

**目标**

1. 让新成员在**半天内**能本地跑起来，并能指出一次任务卡在哪一环。
2. 把四个 Agent 的输入输出、消息类型、产物路径写成**可核对的契约**。
3. 用低风险清理、可观测性、文档与提交纪律，为后续结构和性能改造打底。
4. 每个改造方向都能用现有样例或 mock 数据做回归验证。

**非目标（除非用户明确要求）**

- 不训练/微调模型，不接账号与权限后台。
- 不重建生产级 CI/CD 与 benchmark 平台。
- 不做大规模重写或框架迁移。
- 不修改业务代码来完成本文档任务。

---

## 2. 系统架构与模块地图

### 2.1 全局架构

```text
┌──────────────────────────── 浏览器（Vue 3 SPA） ────────────────────────────┐
│ pages/index.vue → pages/chat/index.vue → pages/task/index.vue               │
│        │ 提交题目+数据（axios）              │ 订阅进度（WebSocket）          │
│        ▼                                    ▼                               │
│  apis/submitModelingApi.ts            utils/websocket.ts + stores/task.ts   │
└────────┬────────────────────────────────────┬───────────────────────────────┘
         │ POST /modeling/                    │ WS /task/{task_id}
         ▼                                    ▼
┌──────────────────────────── FastAPI 后端 ────────────────────────────────────┐
│ routers/modeling_router.py  ──创建 task_id/work_dir，后台任务──┐             │
│ routers/ws_router.py        ──校验 task_id，订阅 Redis 频道──┐ │             │
│                                                               ▼ ▼             │
│                                       services/redis_manager.py              │
│                                       channel: task:<id>:messages            │
│                                                               │              │
│  core/workflow.py  MathModelWorkFlow.execute                  │              │
│    ├─ CoordinatorAgent  拆题                                  │              │
│    ├─ ModelerAgent      建模                                  │              │
│    ├─ CoderAgent        写代码 + 执行 + 反思                  │              │
│    └─ WriterAgent       写论文章节                            │              │
│         │                                                     │              │
│         ├─ tools/local_interpreter.py（Jupyter Kernel）       │              │
│         ├─ tools/e2b_interpreter.py（E2B 云沙盒，可选）       │              │
│         ├─ tools/openalex_scholar.py（文献检索）              │              │
│         └─ tools/notebook_serializer.py（写 notebook.ipynb）  │              │
└───────────────────────────────────────────────────────────────┼──────────────┘
                                                                │
                    backend/project/work_dir/<task_id>/         │
                    ├─ notebook.ipynb                           │
                    ├─ res.json / res.md / res.docx             │
                    ├─ 数据文件、图片                             │
                    └─ 通过 /static/<task_id>/... 对外提供 ──────┘
```

### 2.2 后端模块地图

| 路径 | 职责 | 关键入口 / 说明 |
| --- | --- | --- |
| `backend/app/main.py` | FastAPI 应用装配 | 注册 4 个 router；CORS；`/static` 挂载到 `project/work_dir`（第 48–52 行） |
| `backend/app/core/workflow.py` | 主流程编排 | `MathModelWorkFlow.execute()` 串起四个 Agent 与产物保存 |
| `backend/app/core/agents/agent.py` | Agent 基类 | 对话历史、最大轮次、超长历史压缩（`clear_memory`） |
| `backend/app/core/agents/coordinator_agent.py` | 协调手 | 输入 `ques_all`，输出 `CoordinatorToModeler` |
| `backend/app/core/agents/modeler_agent.py` | 建模手 | 输入 `CoordinatorToModeler`，输出 `ModelerToCoder` |
| `backend/app/core/agents/coder_agent.py` | 代码手 | 工具调用循环 `execute_code`，失败后反思重试 |
| `backend/app/core/agents/writer_agent.py` | 论文手 | 按章节写作，可调用 `search_papers` |
| `backend/app/core/flows.py` | 章节与提示词组装 | `get_solution_flows` / `get_writer_prompt` / `get_write_flows` |
| `backend/app/core/prompts.py` | 各 Agent 的 system prompt 与反思模板 | Prompt 与代码分离，便于评审 |
| `backend/app/core/functions.py` | 工具 schema | `coder_tools`（执行代码）、`writer_tools`（检索文献） |
| `backend/app/core/llm/llm.py` | LLM 调用与消息上报 | 基于 `litellm.acompletion`；按 Agent 类型发布消息 |
| `backend/app/core/llm/llm_factory.py` | 四角色模型工厂 | 每个 Agent 独立 API Key / Model / Base URL |
| `backend/app/tools/interpreter_factory.py` | 解释器选择 | `E2B_API_KEY` 存在时自动切远端，否则本地 |
| `backend/app/tools/local_interpreter.py` | 本地 Jupyter 执行 | `jupyter_client` 启动 kernel；输出写 notebook；收集图片 |
| `backend/app/tools/e2b_interpreter.py` | E2B 云沙盒执行 | 上传数据文件、执行代码、下载/同步产物 |
| `backend/app/tools/notebook_serializer.py` | Notebook 序列化 | 追加代码 cell、输出、图片、错误 |
| `backend/app/tools/openalex_scholar.py` | 文献检索 | OpenAlex API，要求配置 `OPENALEX_EMAIL` |
| `backend/app/services/redis_manager.py` | Redis 连接与发布/订阅 | 频道 `task:<task_id>:messages`；消息同时落 `logs/messages/<task_id>.json` |
| `backend/app/services/ws_manager.py` | WebSocket 连接管理 | 连接列表与单发/广播 |
| `backend/app/routers/modeling_router.py` | 建模任务 API | `POST /modeling`、`POST /example`；后台执行并 3600s 超时 |
| `backend/app/routers/ws_router.py` | 进度 WebSocket | `WS /task/{task_id}`，校验 Redis key 后订阅频道 |
| `backend/app/routers/files_router.py` | 产物文件 API | `GET /files`、`GET /open_folder` |
| `backend/app/routers/common_router.py` | 基础接口 | `/`、`/config`、`/writer_seque`、`/track` |
| `backend/app/schemas/A2A.py` | Agent 间数据契约 | `CoordinatorToModeler`、`ModelerToCoder`、`CoderToWriter`、`WriterResponse` |
| `backend/app/schemas/response.py` | 消息契约 | `SystemMessage` / `AgentMessage` / `ToolMessage` 等 |
| `backend/app/config/setting.py` | 配置入口 | `pydantic-settings`，默认读取 `backend/.env.dev` |
| `backend/app/config/md_template.toml` | 论文章节模板 | 当前只加载 `CompTemplate.CHINA` |
| `backend/app/utils/common_utils.py` | 任务与文件工具 | `create_task_id` / `create_work_dir` / `md_2_docx` / 图片链接转换 |
| `backend/app/tests/` | 现有测试 | `test_common_utils.py`、`test_e2b.py` 等，可作为回归基准 |

### 2.3 前端模块地图

| 路径 | 职责 |
| --- | --- |
| `frontend/src/pages/index.vue` | 产品介绍页 |
| `frontend/src/pages/chat/index.vue` | 建模工作台入口，承载 `UserStepper` 与示例 |
| `frontend/src/pages/task/index.vue` | 任务运行页：左对话、右 Modeler/Coder/Writer 三个 Tab |
| `frontend/src/components/UserStepper.vue` | 上传数据 → 粘贴题目 → 选择模板/语言/格式 → 提交 |
| `frontend/src/components/ChatArea.vue` | 系统消息、用户消息、Agent 消息的对话流 |
| `frontend/src/components/AgentEditor/` | `ModelerEditor.vue`、`CoderEditor.vue`、`WriterEditor.vue` |
| `frontend/src/components/NotebookArea.vue`、`NotebookCell.vue` | Notebook 与代码单元展示 |
| `frontend/src/components/Files.vue` | 产物文件列表 |
| `frontend/src/stores/task.ts` | Pinia 任务仓库：连接 WS、按类型过滤消息、下载消息 |
| `frontend/src/utils/websocket.ts` | `TaskWebSocket` 封装：连接、收消息、发送、关闭 |
| `frontend/src/utils/response.ts` | 与后端 `response.py` 对齐的 TypeScript 消息类型 |
| `frontend/src/utils/request.ts` | axios 实例，`baseURL = VITE_API_BASE_URL` |
| `frontend/src/apis/submitModelingApi.ts` | 提交建模任务（multipart） |
| `frontend/src/apis/commonApi.ts`、`filesApi.ts` | 配置、论文顺序、文件列表、打开目录 |
| `frontend/src/router/index.ts` | 路由：首页 / 对话 / 任务 / 登录 / 示例 |

### 2.4 四个 Agent 的职责与数据流

| Agent | 中文角色 | 输入 | 输出（数据契约） | 主要动作 | 关键文件 |
| --- | --- | --- | --- | --- | --- |
| `CoordinatorAgent` | 协调手 | 用户完整题目 `ques_all` | `CoordinatorToModeler(questions, ques_count)` | 判断是否建模题；拆成背景 + 若干 `quesN`；非建模题直接拒绝 | `coordinator_agent.py` |
| `ModelerAgent` | 建模手 | `CoordinatorToModeler` | `ModelerToCoder(questions_solution)` | 为 `eda`、`quesN`、`sensitivity_analysis` 给出建模方案 | `modeler_agent.py` |
| `CoderAgent` | 代码手 | 建模方案中的子任务 Prompt | `CoderToWriter(code_response, created_images)` | 调用 `execute_code`；执行失败读错误并反思重试；产物写工作目录 | `coder_agent.py` |
| `WriterAgent` | 论文手 | 章节 Prompt + 代码结果 + 可用图片 | `WriterResponse(response_content, footnotes)` | 按模板写章节；可调用 `search_papers`；图片链接转 `/static` | `writer_agent.py` |

**交接要点**

- 协调手与建模手之间是**结构化 JSON**，不是自由文本；协调手返回内容必须以 ` ```json ` 开头，否则视为非建模请求（`coordinator_agent.py:33-35`）。
- 代码手与论文手之间通过 `CoderToWriter` 交接；论文手拿到的是“代码手的文字总结 + 解释器保存的分段输出 + 新生成的图片列表”。
- 论文手不是一次性写全文，而是**按章节增量写**；最后由 `UserOutput` 按固定顺序拼接。
- Agent 之间没有共享内存，靠 `work_dir` 里的文件、解释器中的变量和显式的数据契约传递上下文。

**章节顺序**（`backend/app/models/user_output.py:36-46`）

```text
firstPage（标题/摘要/关键词）
→ RepeatQues（问题重述）
→ analysisQues（问题分析）
→ modelAssumption（模型假设）
→ symbol（符号说明）
→ eda（数据预处理）
→ ques1 … quesN（各问题建模与求解）
→ sensitivity_analysis（敏感性分析）
→ judge（模型评价）
```

### 2.5 一次任务的端到端时序

1. 前端 `UserStepper.vue` 收集题目与数据，`submitModelingApi.ts` 以 `multipart/form-data` 调用 `POST /modeling`。
2. `modeling_router.py` 生成 `task_id`，创建 `backend/project/work_dir/<task_id>/`，保存上传文件。
3. 后端把 `task_id:<task_id>` 写入 Redis，并注册后台任务 `run_modeling_task_async`。
4. 前端跳转 `/task/<task_id>`，`stores/task.ts` 连接 `WS /task/<task_id>`。
5. WebSocket 端校验 Redis 中是否存在该 task，然后订阅 `task:<task_id>:messages`。
6. `MathModelWorkFlow.execute()` 依次调用协调手、建模手、解释器、代码手、论文手；每个阶段通过 `redis_manager.publish_message` 发进度。
7. 代码手循环：LLM 返回 `execute_code` 工具调用 → 解释器执行 → 结果写回对话 → 成功则继续，失败则反思重试（受 `MAX_RETRIES`、`MAX_CHAT_TURNS` 限制）。
8. 每个求解子任务完成后，论文手立即写对应章节，结果写入 `UserOutput`。
9. 全部求解完成后关闭解释器，论文手补写前置章节（摘要、问题重述、假设、符号、评价）。
10. `UserOutput.save_result()` 写 `res.json` 与 `res.md`；路由在任务完成后调用 `md_2_docx()` 生成 `res.docx`。

### 2.6 WebSocket + Redis pub/sub 的交互方式

```text
Agent / Workflow / Interpreter
        │ publish_message(task_id, Message)
        ▼
RedisManager ──► Redis channel: task:<task_id>:messages
        │                    │
        │                    └─► ws_router.py 轮询 pubsub.get_message()
        │                                  │
        │                                  └─► WebSocket 推送给浏览器
        │
        └─► 追加写入 logs/messages/<task_id>.json（便于事后排查）
```

| 环节 | 代码位置 | 说明 |
| --- | --- | --- |
| 建立连接 | `frontend/src/stores/task.ts:15-26` | 拼接 `VITE_WS_URL + /task/<task_id>` |
| 连接校验 | `backend/app/routers/ws_router.py:15-19` | Redis 中无 `task_id:<id>` 则以 1008 关闭 |
| 订阅频道 | `backend/app/services/redis_manager.py:78-83` | `task:<task_id>:messages` |
| 发布消息 | `backend/app/services/redis_manager.py:62-76` | 发布 JSON，并落文件 |
| 消息类型 | `backend/app/schemas/response.py` | `system` / `agent` / `user` / `tool` |
| 前端渲染 | `frontend/src/stores/task.ts:52-117` | 对话区只取 coder/user/system；三个编辑器各取对应 Agent |

**当前边界（需要知道）**

- 这是**单向广播**：浏览器只接收，不向 Agent 发指令；`ChatArea.vue` 的输入框目前只做本地交互。
- 消息是**实时流**，WebSocket 重连后不会自动补发历史；历史可从 `logs/messages/<task_id>.json` 或页面“下载消息”获取。
- `ws_manager.active_connections` 是进程内列表；多 worker 部署时不能依赖它做全局广播，Redis 才是跨进程通道。

### 2.7 产物与静态服务

产物目录：`backend/project/work_dir/<task_id>/`

| 文件 | 生成者 | 用途 |
| --- | --- | --- |
| `notebook.ipynb` | `NotebookSerializer` | 保存代码单元、输出、图片、错误，便于人工复盘 |
| `res.json` | `UserOutput.save_result()` | 各章节结构化结果 |
| `res.md` | `UserOutput.save_result()` | 拼接后的完整论文 |
| `res.docx` | `md_2_docx()`（pypandoc） | 便于提交/继续排版 |
| 数据文件 | 上传接口 | 代码手读取的输入数据 |
| `*.png` / `*.jpg` | 代码手绘图 | 论文插图 |

静态访问：`backend/app/main.py:48-52` 把 `/static` 挂到 `project/work_dir`，因此论文中的图片会被 `transform_link()` 改写为：

```text
<SERVER_HOST>/static/<task_id>/<图片文件名>
```

`SERVER_HOST` 来自 `backend/.env.dev`，默认 `http://localhost:8000`。换部署域名时务必同步修改，否则前端图片会 404。

---

## 3. 运行与部署

### 3.1 方式一：docker compose（推荐给新成员）

```bash
cp backend/.env.dev.example backend/.env.dev
cp frontend/.env.example frontend/.env.development
# 填写 backend/.env.dev 中的模型 Key / Model / Base URL
docker compose up -d
```

| 服务 | 镜像/构建 | 端口 | 关键点 |
| --- | --- | --- | --- |
| `redis` | `redis:alpine` | `6379` | 数据卷 `redis_data` |
| `backend` | `backend/Dockerfile`（Python 3.12 + uv） | `8000` | 加载 `backend/.env.dev`；挂载代码与 `work_dir` |
| `frontend` | `frontend/Dockerfile`（Node 20 + pnpm） | `5173` | 运行 Vite dev server，`--host` 允许外部访问 |

访问：前端 `http://localhost:5173`，后端 `http://localhost:8000`。

> Docker 内 Redis 地址必须写成 `redis://redis:6379/0`；本地直跑则用 `redis://localhost:6379/0`。这是最常见的“连不上 Redis”原因。

### 3.2 方式二：本地开发

**后端**

```bash
cd backend
pip install uv
uv sync
source .venv/bin/activate          # Windows: venv\Scripts\activate.bat
# 先确保本机 Redis 已启动
ENV=DEV uvicorn app.main:app --host 0.0.0.0 --port 8000 \
  --ws-ping-interval 60 --ws-ping-timeout 120 --reload
```

**前端**

```bash
cd frontend
npm install -g pnpm
pnpm i
pnpm run dev
```

**最小自检**

```bash
curl http://localhost:8000/
redis-cli ping
```

### 3.3 配置项

**`backend/.env.dev`**（模板：`backend/.env.dev.example`）

| 配置 | 必填 | 说明 |
| --- | --- | --- |
| `ENV` | 是 | 当前环境标识，模板为 `dev` |
| `COORDINATOR_API_KEY` / `_MODEL` / `_BASE_URL` | 是 / 是 / 否 | 协调手模型；`BASE_URL` 用于中转或自建网关，通常以 `/v1` 结尾 |
| `MODELER_API_KEY` / `_MODEL` / `_BASE_URL` | 是 / 是 / 否 | 建模手模型；建议能力更强的 thinking 模型 |
| `CODER_API_KEY` / `_MODEL` / `_BASE_URL` | 是 / 是 / 否 | 代码手模型 |
| `WRITER_API_KEY` / `_MODEL` / `_BASE_URL` | 是 / 是 / 否 | 论文手模型 |
| `DEFAULT_API_KEY` / `DEFAULT_MODEL` / `DEFAULT_BASE_URL` | 是 / 是 / 否 | 默认模型配置 |
| `MAX_CHAT_TURNS` | 是 | 单 Agent 最大对话轮次，模板为 `60` |
| `MAX_RETRIES` | 是 | 代码失败后的最大反思重试次数，模板为 `5` |
| `E2B_API_KEY` | 否 | 不填走本地 Jupyter；填了会自动切 E2B 云沙盒 |
| `SERVER_HOST` | 是 | 图片/静态资源对外地址，默认 `http://localhost:8000` |
| `OPENALEX_EMAIL` | 建议 | 文献检索需要；未配置时 `search_papers` 会报错 |
| `LOG_LEVEL` / `DEBUG` | 是 | 日志级别与调试开关 |
| `REDIS_URL` | 是 | 本地 `redis://localhost:6379/0`；Docker `redis://redis:6379/0` |
| `REDIS_MAX_CONNECTIONS` | 是 | 连接池上限，模板为 `20` |
| `CORS_ALLOW_ORIGINS` | 是 | 允许的前端来源，逗号分隔 |

**`frontend/.env.development`**（模板：`frontend/.env.example`）

| 配置 | 说明 |
| --- | --- |
| `VITE_API_BASE_URL` | 后端 HTTP 地址，如 `http://localhost:8000` |
| `VITE_WS_URL` | 后端 WebSocket 地址，如 `ws://localhost:8000` |

### 3.4 常见启动问题排查

| 现象 | 高概率原因 | 排查动作 |
| --- | --- | --- |
| 后端启动即报字段缺失 | `backend/.env.dev` 未创建，或必填项为空 | 对照 `setting.py` 的字段逐项补齐 |
| 页面能开，提交任务 500 | Redis 未启动或 `REDIS_URL` 不通 | `redis-cli ping`；Docker 内用 `redis://redis:6379/0` |
| WebSocket 立即断开（1008） | 任务不存在/已过期；`task_id:<id>` 只在创建后 10 小时有效 | 从当前任务页重新进入；确认 `POST /modeling` 成功返回 `task_id` |
| 进度一直不动 | 后台任务异常但前端只看到“任务开始处理” | 看后端日志；看 `logs/messages/<task_id>.json` |
| 代码能跑但论文没图 | `SERVER_HOST` 与访问地址不一致，或图片未被识别 | 检查 `SERVER_HOST`；检查产物目录是否有图片；检查 `transform_link` 生成的 URL |
| 文献检索报错 | 未配置 `OPENALEX_EMAIL` | 在 `backend/.env.dev` 填入 OpenAlex 注册邮箱 |
| `res.docx` 未生成 | `pypandoc-binary` 未安装/转换失败 | `uv sync` 确认依赖；查看任务末尾日志 |
| 远端沙盒初始化失败 | 配了 `E2B_API_KEY` 但 Key 无效/额度不足 | 临时清空 `E2B_API_KEY` 回退本地内核 |
| 前端接口 404 或跨域 | `VITE_API_BASE_URL` 错、CORS 未包含前端地址 | 检查 `CORS_ALLOW_ORIGINS` 与浏览器 Network |
| `/docs` 正常但 `/config` 报错 | `common_router.py` 仍读取已不在 `Settings` 中的 `DEEPSEEK_*` 字段（配置漂移） | 当前先避开该接口；改造时统一配置来源 |

> 说明：最后一条是本次盘点的真实发现，属于待清理项，不影响主流程启动。

### 3.5 最小验收清单

- [ ] `redis-cli ping` 返回 `PONG`
- [ ] 后端 `GET /` 返回 `{"message": "Hello World"}`
- [ ] 前端能打开 `http://localhost:5173`
- [ ] 提交一道带 `.csv` 的题目，能看到“识别用户意图和拆解问题ing...”
- [ ] 任务结束后，`backend/project/work_dir/<task_id>/` 下有 `notebook.ipynb`、`res.md`
- [ ] `res.md` 中的图片链接能在浏览器打开

---

## 4. 术语表（数学建模 ↔ 工程双向解释）

### 4.1 数学建模术语：给工程背景同学

| 术语 | 通俗解释 | 在本项目中的落点 |
| --- | --- | --- |
| 数学建模 | 把现实问题翻译成数学语言，求出结果再解释回去 | 协调手拆题 + 建模手给方案 + 代码手求解 |
| 拆题 | 把一道大题拆成背景与若干小问 | `CoordinatorAgent` → `questions`（`background`、`ques1..N`） |
| 建模 | 选择变量、假设、目标函数、约束与求解方法 | `ModelerAgent` → `questions_solution` |
| 求解 | 用算法/数值方法算出结果 | `CoderAgent` 执行 Python |
| EDA | 探索性数据分析：看分布、缺失、异常、相关性 | `Flows.get_solution_flows()` 的 `eda` 子任务 |
| 敏感性分析 | 改变关键参数，看结论是否稳定 | `sensitivity_analysis` 子任务与章节 |
| 模型假设 | 为了可解而做的简化条件 | `modelAssumption` 章节 |
| 符号说明 | 统一变量记号，避免前后不一致 | `symbol` 章节 |
| 问题重述 | 用自己的话复述题目，证明理解正确 | `RepeatQues` 章节 |
| 模型评价 | 说明优点、缺点、改进与推广 | `judge` 章节 |
| 国赛 / 美赛 | 国内/美国大学生数学建模竞赛，模板与语言不同 | `CompTemplate.CHINA` / `AMERICAN`；当前实际只加载 CHINA 模板 |

### 4.2 工程术语：给数学/经济背景同学

| 术语 | 用建模语言解释 | 本项目中的具体含义 |
| --- | --- | --- |
| Agent（智能体） | 一个“有分工的角色”，有自己的目标和工具 | 协调手/建模手/代码手/论文手各是一个 Agent |
| Workflow（工作流） | 一张固定的“解题步骤表” | `MathModelWorkFlow.execute()` 按顺序调用四个 Agent |
| Prompt（提示词） | 给模型的“题目说明 + 格式要求” | `prompts.py`、`md_template.toml`、`flows.py` 中拼装 |
| LLM（大语言模型） | 负责理解与生成文字/代码的模型 | 通过 `litellm` 调用，四个角色可配不同模型 |
| Notebook | 可边写代码边看结果的“实验记录本” | `notebook.ipynb`，每个代码单元和输出都会保存 |
| Kernel（内核） | 真正执行 Notebook 代码的 Python 进程 | 本地用 `jupyter_client` 启动 `python3` kernel |
| 沙盒（Sandbox） | 隔离的运行环境，代码在里面跑，不弄脏本机 | 本地 Jupyter 或 E2B 云沙盒 |
| WebSocket | 浏览器与服务器之间的“长电话”，可实时推送 | `/task/{task_id}`，把 Agent 进度实时显示在页面 |
| pub/sub（发布/订阅） | 像广播电台：有人发，所有订阅者收 | Redis 频道 `task:<task_id>:messages` |
| 环境变量 | 不写进代码的“机器配置”，如钥匙和地址 | `backend/.env.dev`、`frontend/.env.development` |
| API Key | 调用模型服务的“门禁卡” | 每个 Agent 一组 `*_API_KEY` |
| Base URL | 模型服务的“电话总机地址” | 可指向官方或中转网关，常以 `/v1` 结尾 |
| `task_id` | 一次任务的“流水号” | 形如 `20250428-200915-ebc154d4` |
| `work_dir` | 这次任务的“文件夹” | `backend/project/work_dir/<task_id>/` |
| `/static` | 把服务器文件夹当网页资源提供 | 论文图片通过 `/static/<task_id>/...` 访问 |
| Markdown | 轻量排版语言，`#` 标题、`**粗体**` | `res.md`；前端用 `marked` + `katex` 渲染 |
| LaTeX | 学术排版系统，公式强但环境重 | 枚举中有 `FormatOutPut.LaTeX`，当前主链路走 Markdown + DOCX |
| DOCX | Word 文档 | `res.docx`，由 `pypandoc` 从 Markdown 转换 |
| Git 提交 | 给代码拍一张“存档快照” | 约定“完成一个组件提交一次” |

### 4.3 容易混淆的三组词

| 容易混淆 | 区别 |
| --- | --- |
| 建模 vs 求解 | 建模是“选什么模型、怎么设变量”；求解是“把数算出来”。建模手不执行代码，代码手才执行。 |
| Agent 消息 vs 系统消息 | Agent 消息是某个角色的产出（`agent_type` 区分）；系统消息是流程进度/错误提示（`type` 为 info/success/error）。 |
| Redis 频道 vs 产物文件 | 频道只负责实时推送，不保证重连补发；要复盘看 `logs/messages/` 与 `work_dir` 里的文件。 |

---

## 5. 协作规范

### 5.1 角色分工

| 角色 | 主要职责 | 不该越界做的事 | 交付物 |
| --- | --- | --- | --- |
| 架构师 | 模块边界、调用链梳理、改造路线、方案评审 | 不直接大改业务实现 | 架构说明、评审意见、路线表 |
| 后端工程师 | `backend/app/core`、`tools`、`routers`、`services` 的实现与测试 | 不擅自改前端契约与产物格式 | 可运行的后端改动 + 回归说明 |
| 前端工程师 | `frontend/src` 的页面、组件、状态与 WS 交互 | 不绕过后端契约自造字段 | 可复现的页面改动 + 截图/录屏 |
| 数学/经济成员 | 题目样例、建模合理性、论文结构与术语校验 | 不直接改 Agent 编排代码 | 样例题、验收标准、问题清单 |
| 测试/文档 | 回归清单、启动验收、文档同步 | 不在未确认时改业务逻辑 | 测试记录、文档更新 |

**跨角色协作原则**

1. 先对齐**数据契约**（`schemas/A2A.py`、`schemas/response.py`），再改实现。
2. 前端只依赖契约字段，不依赖后端内部函数名。
3. 数学/经济成员提出的是“期望行为”，由工程成员翻译成可执行改动。
4. 任何跨模块改动，必须在提交说明里写清影响面与回归方式。

### 5.2 提问格式（提 Issue / 群里求助都适用）

```text
【背景】我在做什么任务，用的哪个分支/提交
【现象】我期望看到什么，实际看到什么（贴报错原文，不要只截图）
【复现】1. … 2. … 3. …
【范围】影响哪个模块/页面/接口
【已排查】我试过什么，排除了什么
【需要】需要谁协助，期望的交付形式
```

**反例**：“跑不起来，怎么办？”——缺少现象、复现与范围，别人只能猜。

### 5.3 交付格式（提 PR / 交付组件时）

```text
【改了什么】一句话说明组件与目标
【为什么】对应哪个改造方向/问题
【影响面】后端/前端/配置/产物格式，是否向后兼容
【怎么验证】命令、页面路径、预期结果
【风险与回滚】最坏情况是什么，如何撤回
【截图/日志】关键证据
```

**Definition of Done（完成定义）**

- [ ] 代码可运行，启动无新增报错
- [ ] 至少一条回归路径已验证（现有测试、mock 数据或 `app/example` 样例）
- [ ] 契约变化已同步前端类型与文档
- [ ] 没有提交 `.env.dev`、`work_dir`、`logs`、`node_modules`、`.venv`
- [ ] 提交信息符合 5.5 的格式

### 5.4 当前五大改造方向

| # | 方向 | 目标 | 当前状态（代码盘点） |
| --- | --- | --- | --- |
| 1 | 图像链路 | 让“生成图 → 看懂图 → 引用对图”可验证 | 已有图片生成、收集、前端展示与链接改写；视觉理解未接入（`local_interpreter.py` 有 TODO），图片引用仍有 TODO（`workflow.py`） |
| 2 | 云端部署 | 一套配置在本地/容器/云端都能复现 | `docker-compose.yml` 三服务、E2B 适配器与工厂切换已具备；云端链路缺端到端验证与超时恢复 |
| 3 | 跨角色沟通 | 四个 Agent 的交接可追踪、可定位、可扩展 | A2A schema、Redis pub/sub、WebSocket 已连通；目前是单向串行流水线，无人工介入与断线补发 |
| 4 | LaTeX/排版成本 | 降低排版门槛，保证公式与中文可用 | 已走 Markdown 模板 + `pypandoc` 转 DOCX；LaTeX 枚举存在但主链路未打通，公式显示仍有 TODO |
| 5 | 版本管理 | 小步提交、可回滚、可评审 | 仓库已 Git 化；缺提交粒度与分支约定，本轮起执行“一组件一提交” |

> 五个方向与第 1.2 节的五个停滞点一一对应。排序原则：先低风险清理与可观测性，再结构调整，最后性能与体验。

### 5.5 Git 版本管理约定

**基本纪律：每完成一个可独立验证的组件，提交一次。**

不要把“后端 + 前端 + 文档 + 配置”混在一个提交里；也不要把半个组件提交上去。一个提交应能回答：“这次改动单独回滚，会不会破坏别的功能？”

**分支建议**

| 类型 | 命名 | 示例 |
| --- | --- | --- |
| 功能/改造 | `feat/<模块>-<主题>` | `feat/coder-image-link` |
| 修复 | `fix/<模块>-<问题>` | `fix/ws-reconnect` |
| 文档 | `docs/<主题>` | `docs/collaboration-guide` |
| 清理/重构 | `refactor/<模块>-<主题>` | `refactor/config-drift` |

- `main` 保持可启动；个人改动走短分支，合并前先同步 `main`。
- 不直接在 `main` 上堆未验证的实验代码。
- 不在仓库里提交密钥；`.env.dev`、`.env.development` 已被 `.gitignore` 忽略。

**提交信息写法（Conventional Commits，中文描述）**

```text
<type>(<scope>): <一句话说明>

<可选：为什么改、影响面、验证方式>
```

| type | 用途 |
| --- | --- |
| `feat` | 新能力 |
| `fix` | 修复缺陷 |
| `refactor` | 不改变行为的结构调整 |
| `docs` | 文档 |
| `test` | 测试 |
| `chore` | 依赖、脚本、配置清理 |

示例：

```text
feat(coder): 收集每个子任务新生成的图片并传给论文手

- 在 LocalCodeInterpreter 中按section记录图片
- workflow 将 created_images 传入 WriterAgent
- 验证：跑 example 样例，res.md 中出现对应图片链接
```

```text
fix(ws): 任务不存在时以 1008 关闭连接并提示前端

验证：访问 /task/not-exist，前端收到关闭事件而非无限重连
```

**提交前检查**

```bash
git status --short
git diff --stat
# 确认没有 .env、work_dir、logs、node_modules、.venv
```

---

## 6. 当前改造路线摘要

> 每个方向一句话：**目标 + 当前状态**。详细验证方式见 5.3 与 6.2。

### 6.1 一页纸路线表

| 优先级 | 方向 | 一句话目标 | 一句话现状 |
| --- | --- | --- | --- |
| P0 | 可观测性与启动体验 | 让任何人按文档能启动，并能从日志/消息文件定位卡点 | 启动文档已补齐；`logs/messages/<task_id>.json` 可复盘；`/config` 仍有配置漂移 |
| P0 | 版本管理 | 用“一组件一提交”保证每次改动可回滚、可评审 | 约定已建立；需在后续提交中实际执行 |
| P1 | 跨角色沟通 | 把四 Agent 的交接固化为契约，并补上状态与断线可恢复 | A2A 契约与 Redis/WS 已通；仍是单向串行，无补发/人工介入 |
| P1 | 图像链路 | 让图片从生成到引用全链路可验证 | 生成/收集/展示/链接改写已有；视觉理解与引用校验未完成 |
| P2 | 云端部署 | 本地与云端同一套配置可复现，失败可恢复 | compose 与 E2B 适配器已有；云端端到端与超时恢复待验证 |
| P2 | 排版成本 | Markdown 为主、DOCX 兜底，逐步评估 LaTeX | Markdown→DOCX 已落地；LaTeX 主链路与公式显示待完善 |

### 6.2 建议的推进顺序

1. **先做低风险清理**：统一配置来源（清理 `DEEPSEEK_*` 漂移）、补启动自检、把已知 TODO 归档成清单。
2. **再做可观测性**：为每个阶段补统一的任务状态与错误码；前端能区分“排队/执行/失败/完成”。
3. **然后固化契约**：A2A 字段、消息类型、产物命名一旦变更必须同步前端类型与文档。
4. **最后做结构与体验**：图片理解、云端执行、断线补发、人工介入、LaTeX 模板。

### 6.3 每个方向的验证基线

| 方向 | 最小验证方式 |
| --- | --- |
| 可观测性 | 启动后提交样例，能从页面与 `logs/messages/<task_id>.json` 对上每个阶段 |
| 版本管理 | 任选一个组件提交，单独 revert 后项目仍能启动 |
| 跨角色沟通 | 断开 WS 再重连，页面状态不混乱；消息类型与 `response.ts` 一致 |
| 图像链路 | 样例任务生成的每张图都能在 `res.md` 中打开，且归属正确章节 |
| 云端部署 | 清空本地 kernel 依赖，仅靠 E2B 完成一次完整任务 |
| 排版成本 | `res.md` 公式在前端正常渲染，`res.docx` 能打开且图片不丢 |

---

## 7. 附录

### 7.1 关键文件速查

| 想改什么 | 先看哪里 |
| --- | --- |
| 调整四 Agent 的模型 | `backend/app/core/llm/llm_factory.py`、`backend/.env.dev` |
| 调整拆题/建模提示词 | `backend/app/core/prompts.py` |
| 调整章节顺序或模板 | `backend/app/core/flows.py`、`backend/app/config/md_template.toml`、`backend/app/models/user_output.py` |
| 调整代码执行环境 | `backend/app/tools/interpreter_factory.py`、`local_interpreter.py`、`e2b_interpreter.py` |
| 调整前端消息过滤 | `frontend/src/stores/task.ts` |
| 调整 WebSocket 行为 | `frontend/src/utils/websocket.ts`、`backend/app/routers/ws_router.py` |
| 调整产物静态访问 | `backend/app/main.py`、`backend/app/utils/common_utils.py` |
| 调整任务提交表单 | `frontend/src/components/UserStepper.vue`、`frontend/src/apis/submitModelingApi.ts` |

### 7.2 已知 TODO 与风险（来自代码，不是猜测）

| 位置 | 内容 | 影响 |
| --- | --- | --- |
| `workflow.py` | `## TODO: 图片引用错误` | 论文图片可能归属/引用不正确 |
| `local_interpreter.py` | `# TODO: 视觉模型解释图像` | 模型看不到图，只能看到“图片已生成” |
| `common_utils.py` | `# TODO: fix 公式显示` | Markdown/DOCX 公式可能渲染异常 |
| `common_router.py` | 读取 `settings.DEEPSEEK_MODEL` 等旧字段 | `/config` 可能报错（配置漂移） |
| `workflow.py` | `create_interpreter(kind="local", ...)` | 实际是否走 E2B 由 `E2B_API_KEY` 决定，阅读时容易误解 |
| `UserStepper.vue` / `submitModelingApi.ts` | 模板选项存在，但提交时 `comp_template` 固定为 `CHINA` | 美赛模板尚未真正打通 |
| `ws_router.py` | 只转发实时 pub/sub | 断线重连不补发历史消息 |
| `pyproject.toml` | `celery`、`daytona` 未被代码引用 | 冗余依赖，增加安装体积与误解成本 |

### 7.3 文档维护约定

- 本文档随**契约变化**更新：`schemas/A2A.py`、`schemas/response.py`、产物路径、环境变量。
- 每完成一个改造方向的一个组件，在 6.1 更新“现状”一列，并在提交信息中引用本文档章节。
- 不在本文档里写未经验证的“计划完成时间”；只写目标、现状、验证方式。

---

**最后更新**：2026-12-15  
**维护者**：架构师（存量改造）  
**反馈方式**：在团队群里按 5.2 的提问格式提出，或在对应 Git 提交/PR 中评论。
