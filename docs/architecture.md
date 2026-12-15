# 架构与接口契约

本文描述 MathModelAgent 的模块边界与对外契约，是前后端、以及后续改造的对照基准。
文中路径均指向仓库中的真实文件；改动接口或消息结构时请同步更新本文与 `CHANGELOG.md`。

## 1. 系统概览

```
浏览器 (Vue3 SPA)
   │  HTTP /api/*            │ WebSocket /ws/task/{task_id}
   ▼                         ▼
FastAPI (backend/app/main.py)
   │  BackgroundTasks 触发 MathModelWorkFlow
   ▼
core/workflow.py ──► agents/CoordinatorAgent ─► ModelerAgent ─► CoderAgent ─► WriterAgent
   │                        │                       │              │
   │                        │                       │              └─ tools/local_interpreter.py | e2b_interpreter.py
   │                        │                       └─ tools/openalex_scholar.py（文献检索）
   │                        └─ core/llm/llm_factory.py（litellm 多厂商）
   ▼
Redis pub/sub  channel: task:{task_id}:messages ──► routers/ws_router.py ──► 浏览器
   │
   ▼
project/work_dir/{task_id}/  （res.md、res.json、notebook.ipynb、images.json、validation.json、图片/数据）
   └─ 以 /static 挂载（backend/app/main.py）
```

一次任务的主链路：

1. `POST /modeling`（[modeling_router.py](../backend/app/routers/modeling_router.py)）创建 `task_id`、落盘上传文件、写入 Redis 键 `task_id:{task_id}`，随后用 `BackgroundTasks` 启动 `run_modeling_task_async`。
2. 前端用 `task_id` 连接 WebSocket，后端订阅 Redis 频道并转发消息。
3. `core/workflow.py` 依次执行拆题 → 建模 → 逐章节“代码手求解 + 论文手写作” → 收尾章节写作 → `save_result()` → 成稿校验 → 按 `EXPORT_FORMATS` 导出（md/docx/tex/pdf）。
4. 产物落在 `project/work_dir/{task_id}/`，前端通过 `/static/{task_id}/...` 读取。

## 2. 模块边界

| 模块 | 路径 | 职责 | 不负责 |
| --- | --- | --- | --- |
| 入口与装配 | [backend/app/main.py](../backend/app/main.py) | FastAPI 实例、CORS、`/static` 挂载、Redis 启动自检 | 业务编排 |
| HTTP 路由 | [backend/app/routers/](../backend/app/routers) | 参数校验、任务创建、文件查询、配置查询 | Agent 逻辑 |
| WebSocket | [backend/app/routers/ws_router.py](../backend/app/routers/ws_router.py) | 连接鉴权（Redis 键存在性）、Redis pub/sub → WS 转发 | 生成消息内容 |
| 主流程 | [backend/app/core/workflow.py](../backend/app/core/workflow.py) | 编排四个 Agent、图片注册、成稿落盘与校验 | 单步实现细节 |
| 流程提示词 | [backend/app/core/flows.py](../backend/app/core/flows.py) | 求解/写作子任务的 prompt 组装、章节顺序派生 | 调用 LLM |
| Agent | [backend/app/core/agents/](../backend/app/core/agents) | Coordinator / Modeler / Coder / Writer 各自工具循环 | 进程级调度 |
| LLM 工厂 | [backend/app/core/llm/](../backend/app/core/llm) | 按角色绑定 api_key / model / base_url（litellm） | 业务语义 |
| 执行器 | [backend/app/tools/](../backend/app/tools) | 本地 Jupyter kernel 与 E2B 沙盒、notebook 序列化、文献检索 | 写作内容 |
| 附件解析 | [backend/app/tools/attachment_parser.py](../backend/app/tools/attachment_parser.py) | pdf/docx/md/txt 抽取正文、图片落盘登记与启发式分类、题目上下文拼装 | 视觉模型读图 |
| 章节顺序 | [backend/app/config/sections.py](../backend/app/config/sections.py) | 从 `md_template.toml` 的 `section_order` 派生章节顺序 | 章节模板文案 |
| 成稿校验 | [backend/app/core/paper_validator.py](../backend/app/core/paper_validator.py) | res.md 的图片/章节/公式/表格检查（非阻断） | 修复内容 |
| 数据模型 | [backend/app/schemas/](../backend/app/schemas) | HTTP、WS、A2A 的数据结构 | 业务校验之外的处理 |
| 消息通道 | [backend/app/services/redis_manager.py](../backend/app/services/redis_manager.py) | 发布/订阅、消息落盘 `logs/messages/{task_id}.json`、`ping()` 连通性探测 | 前端展示 |
| 可观测性 | [backend/app/utils/observability.py](../backend/app/utils/observability.py) | 结构化日志、`trace.jsonl` 轨迹、token/成本汇总（`usage.json`） | 指标采集与告警平台 |
| 前端 | [frontend/src/](../frontend/src) | 提交任务、WS 订阅、结果展示（`utils/websocket.ts`、`stores/task.ts`） | 建模计算 |

## 3. HTTP 接口契约

同源部署下前端基址为 `/api`（[frontend/src/utils/request.ts](../frontend/src/utils/request.ts)，由 nginx 或 vite dev proxy 去掉 `/api` 前缀）；跨域部署时可覆盖 `VITE_API_BASE_URL`。

| 方法 | 路径（后端真实路由） | 入参 | 返回 | 说明 |
| --- | --- | --- | --- | --- |
| GET | `/` | - | `{"message": "Hello World"}` | 健康检查 |
| GET | `/config` | - | 环境、四组模型角色 + default 的 `model`/`base_url`、`max_chat_turns`、`max_retries`、`cors_allow_origins` | 不返回任何密钥 |
| GET | `/writer_seque` | - | `string[]`（章节键数组，如 `["firstPage", ..., "judge"]`） | 前端用于给写作内容排序 |
| GET | `/track` | `task_id` | `null` | 未实现（占位） |
| POST | `/modeling` | form: `ques_all`、`comp_template`、`format_output`、`files[]`（可选）、`image_descriptions`（可选，JSON：文件名→说明） | `{"task_id", "status": "processing", "attachments", "warnings", "vision_configured", "exports"}` | 主入口；无附件也允许提交；附件解析结果进入题目上下文；`exports` 为按 `EXPORT_FORMATS` 推断的产物地址（含 tex） |
| POST | `/attachments/parse` | form: `files[]`（可多选） | `{"attachments": [...], "warnings": [...], "vision_configured": bool}` | 提交前解析题目附件（临时目录，不建任务）；已配置视觉模型时返回图片摘要 |
| GET | `/exports` | `task_id` | `{"task_id", "formats", "static_base", "artifacts": [...], "warnings", "tex"}` | 读取 `exports.json`；任务未完成时返回 `status: "pending"` 的计划 |
| GET | `/traces` | `task_id` | `{"task_id", "trace_url", "status", "event_count", "started_at", "ended_at", "duration_ms", "retries", "stages": [...], "errors": [...], "usage"}` | 读取 `trace.jsonl` 的阶段摘要；轨迹未生成时返回 `status: "pending"`，风格同 `/exports` |
| GET | `/healthz` | - | `{"status": "ok"\|"degraded", "redis": {"ok", "url", "timeout_seconds"}, "models": [...], "vision": {...}, "exports": {...}}` | Redis 连通性 + 各角色模型是否配置；只返回 `api_key_configured` 布尔值，不含密钥；`degraded` 仍是 HTTP 200 |
| POST | `/example` | JSON: `example_id`、`source` | `{"task_id", "status": "processing"}` | 跑 `app/example/example/<source>` 样例 |
| GET | `/files` | `task_id` | `{"files": string[]}` | 列出工作目录文件 |
| GET | `/open_folder` | `task_id` | `{"message", "work_dir"}` | 仅本机桌面环境可用 |
| GET | `/static/{task_id}/{filename}` | - | 静态文件 | `project/work_dir` 的挂载点 |

枚举取值来自 [schemas/enums.py](../backend/app/schemas/enums.py)：`CompTemplate` = `CHINA` / `AMERICAN`（当前未支持美赛模板，服务端显式回退 CHINA 并告警），`FormatOutPut` = `Markdown` / `LaTeX`。

`attachments` 元素是对外摘要（[attachment_parser.py](../backend/app/tools/attachment_parser.py) `summarize_attachment`）：`filename`、`kind`、`status`、`category`、`source`、`page`、`description`、`vision_status`、`vision_model`、`vision_summary`、`vision_summary_text`、`vision_error`。`vision_status` 取值 `success` / `failed` / `unconfigured` / `skipped`（`skipped` = 已有人工说明或超过单任务图片上限）。`vision_configured` 为真要求 `VISION_MODEL` 与 `VISION_API_KEY` 同时存在。

> 注意：`/writer_seque` 实际返回裸数组，而前端类型声明为 `{ writer_seque: string[] }`（[frontend/src/apis/commonApi.ts](../frontend/src/apis/commonApi.ts)），前端用 `Array.isArray(res.data)` 兼容。改动时以实际返回为准。

## 4. WebSocket 事件契约

- 后端路由：`/task/{task_id}`（[ws_router.py](../backend/app/routers/ws_router.py)）。前端连接 `/ws/task/{task_id}`，由 nginx / vite dev proxy 去掉 `/ws` 前缀转发。
- 连接前置条件：Redis 中存在键 `task_id:{task_id}`，否则以 `1008 Task not found` 关闭。
- 后端订阅 Redis 频道 `task:{task_id}:messages`，把消息原样 JSON 转发给浏览器；**前端目前不使用该连接发送业务消息**（`TaskWebSocket.send` 仅保留能力）。
- 服务端只发不收，消息结构定义在 [schemas/response.py](../backend/app/schemas/response.py)，公共字段：

| 字段 | 说明 |
| --- | --- |
| `id` | uuid4，消息唯一标识 |
| `msg_type` | `system` / `agent` / `user` / `tool` |
| `content` | 文本内容（`SystemMessage` 使用） |

按类型细分：

| `msg_type` | 关键字段 | 产生位置 |
| --- | --- | --- |
| `system` | `type`: `info` / `warning` / `success` / `error` | `workflow.py`、各 Agent 的进度与错误提示 |
| `agent` | `agent_type`: `CoordinatorAgent` / `ModelerAgent` / `CoderAgent` / `WriterAgent`；`WriterMessage` 额外带 `sub_title` | 各 Agent |
| `tool` | `tool_name`: `execute_code` / `search_scholar`；`input`；`output`（`OutputItem[]`：`stdout` / `stderr` / `result` / `error`） | 代码执行、文献检索 |

约束：新增/修改事件字段必须在本文登记，并确认 [frontend/src/stores/task.ts](../frontend/src/stores/task.ts) 的消费逻辑兼容。

## 5. Redis 使用

| 键 / 频道 | 类型 | 用途 | 过期 |
| --- | --- | --- | --- |
| `task_id:{task_id}` | string | 任务存在性标记，WS 连接时校验 | 36000s |
| `task:{task_id}:messages` | pub/sub channel | 任务进度消息广播 | - |
| `logs/messages/{task_id}.json` | 文件 | 消息追加落盘，便于排查 | - |

## 6. A2A 数据结构

定义在 [schemas/A2A.py](../backend/app/schemas/A2A.py)，是 Agent 之间的交接契约：

| 结构 | 字段 | 由谁产出 → 谁消费 |
| --- | --- | --- |
| `CoordinatorToModeler` | `questions: dict`、`ques_count: int` | CoordinatorAgent → ModelerAgent |
| `ModelerToCoder` | `questions_solution: dict[str, str]` | ModelerAgent → CoderAgent / Flows |
| `CoderToWriter` | `code_response`、`code_output`、`created_images: list[str]`、`image_captions: dict[str, str]` | CoderAgent → WorkFlow（登记图片注册表） |
| `WriterResponse` | `response_content`、`footnotes` | WriterAgent → UserOutput |

`image_captions` 由 CoderAgent 的 `record_image_captions` 工具回传（[core/functions.py](../backend/app/core/functions.py)），缺失时由 [core/image_registry.py](../backend/app/core/image_registry.py) 按文件名派生图题。

## 7. 产物与章节

`project/work_dir/{task_id}/` 下：

| 文件 | 说明 |
| --- | --- |
| `res.json` | 各章节写作结果（`UserOutput.res`） |
| `res.md` | 拼接后的成稿，含参考文献与图片引用 |
| `res.docx` | `md_2_docx` 导出，可配置 `DOCX_REFERENCE_DOC` 指定官方模板 |
| `res.tex` | `EXPORT_FORMATS` 含 `tex` 时由 pypandoc 生成（ctexart standalone），可配置 `LATEX_TEMPLATE` 指定官方模板 |
| `res.pdf` | `EXPORT_FORMATS` 含 `pdf` 且环境有 xelatex 时编译生成，否则跳过 |
| `exports.json` | 导出结果：`formats` / `artifacts`（`format`/`filename`/`url`/`status`/`error`）/ `warnings` / `tex` |
| `trace.jsonl` | 任务轨迹，一行一个事件：`ts` / `event`(`start`/`end`/`fail`/`retry`/`usage`) / `task_id` / `agent` / `stage` / `subtask` / `status` / `duration_ms` / `error`（失败与重试）/ `prompt_tokens` 等（`usage`） |
| `usage.json` | 用量汇总：`price`（未配置单价为 `null`）/ `total` / `by_agent` / `by_stage`，字段 `calls` / `prompt_tokens` / `completion_tokens` / `total_tokens` / `cost` |
| `images.json` | 图片注册表：`section` / `filename` / `caption` / `source` / `exists` |
| `validation.json` | 成稿校验结果：`passed` + `issues` |
| `attachments.json` | 题目附件元数据：`filename` / `kind`(text/image/data) / `status`(parsed/saved/failed) / `size` / `text_chars` / `category`(diagram/photo/unknown) / `is_question_image` / `description` / `source`(upload/pdf/docx) / `page` / `content_hash` / `vision_status` / `vision_model` / `vision_summary` / `vision_summary_text` / `vision_error`；pdf/docx 源条目另带 `image_count` |
| `notebook.ipynb` | 代码执行记录 |

题目附件链路（图像阶段 B + C）：

1. 上传后 [tools/attachment_parser.py](../backend/app/tools/attachment_parser.py) 解析：pdf/docx/md/txt 抽取正文（单文件 2 万字、合计 3 万字截断）。图片统一登记：直接上传的 png/jpg、pdf 页面对象（`pypdf` 的 `page.images`）、docx `word/media` 内嵌图，均落盘到任务目录并记录 `source` / `page` / `content_hash`，按启发式分类为 `diagram`（图表/公式，可走 tikz 重建）、`photo`（自然图像）、`unknown`。单文件内嵌图片上限 20 张，emf/wmf 等不支持格式跳过并记日志。
2. 视觉摘要：[tools/vision.py](../backend/app/tools/vision.py) 在 `VISION_MODEL` 与 `VISION_API_KEY` 同时存在时，对每张图调用一次 Qwen-VL（DashScope OpenAI 兼容模式，`VISION_BASE_URL` 可覆盖），产出结构化摘要（图类型、坐标轴、数据要点、关键文字、数学符号），并拼成注入文本。成本控制：内容 sha256 去重 + 进程内缓存（`/attachments/parse` → `/modeling` 同一张图只调用一次）、单任务 `VISION_MAX_IMAGES` 上限、失败重试 `VISION_MAX_RETRIES`、超时 `VISION_TIMEOUT`；已有人工说明的图片不再调用。
3. 注入顺序：用户图片说明 > 视觉摘要 > 占位提示；正文与摘要拼成【附件解析文本】/【题目图片】追加到 `ques_all`，随 `problem.ques_all` 进入拆题（[workflow.py](../backend/app/core/workflow.py) `CoordinatorAgent.run`）与写作（[flows.py](../backend/app/core/flows.py) `get_write_flows` 的 `bg_ques_all`），纯文本题目不追加、路径不变。
4. 未配置视觉模型或调用失败时保持「人工图片说明」回退：`/attachments/parse` 与 `/modeling` 的 `warnings` 给出明确提示，`attachments.json` 留痕，任务不中断。

章节顺序的唯一来源是 [config/md_template.toml](../backend/app/config/md_template.toml) 顶部的 `section_order`（`"ques{n}"` 按题目数展开），`core/flows.py` 与 `models/user_output.py` 均通过 [config/sections.py](../backend/app/config/sections.py) 派生，不再各自硬编码。

导出链路（[utils/export_utils.py](../backend/app/utils/export_utils.py)）：

1. `EXPORT_FORMATS`（默认 `md,docx`，与改造前一致）决定产物集合，逗号分隔，可选 `md` / `docx` / `tex` / `pdf`；`pdf` 自动带上 `tex`，未知值忽略并告警。
2. `md` 由 `UserOutput.save_result` 写好，导出阶段只登记状态；`docx` 仍复用 `md_2_docx`（`DOCX_REFERENCE_DOC` 行为不变）。
3. `tex`：pypandoc 把 `res.md` 转成 `ctexart` 独立文档（`--standalone`、`--number-sections`、关闭 `auto_identifiers` 避免中文标题生成 `ux...` 标签），保留 `$...$`/`$$...$$` 数学与表格；图片地址统一改写为产物目录可解析的相对路径（`/static/<task_id>/x.png`、绝对 URL、本地绝对路径 → `x.png`）。`LATEX_TEMPLATE` 非空且文件存在时作为 pandoc `--template`，缺失则回退默认模板并告警；官方模板文件不入库。
4. `pdf`：`LATEX_ENGINE`（默认 `xelatex`）存在才编译 `res.tex`，连跑两遍收敛引用；引擎缺失时状态 `skipped` 并提示安装 `texlive-xetex`/`texlive-lang-chinese`（macOS `brew install --cask mactex`），不引入重型系统依赖。
5. 单步失败只记 `warnings` 与状态，不影响 md/docx，也不中断任务；结果写 `exports.json`，通过 `GET /exports?task_id=` 查询，产物统一走 `/static/<task_id>/`。

## 8. 可观测性

实现集中在 [utils/observability.py](../backend/app/utils/observability.py)，三路输出互相独立，任何一路写失败都不影响建模主流程。

1. **结构化日志**：`log_event()` 在原有 loguru 单行格式（时间/级别/模块/行号）后追加 `key=value` 字段，统一为 `task_id` / `agent` / `stage` / `subtask` / `status` / `duration_ms` / `error`（`usage` 日志另有 `tokens` / `cost`，重试另有 `attempt` / `max_attempts`）。空值省略，含空白的值加引号，控制台与 `logs/*.log` 仍可读。
2. **阶段与事件**：`stage_scope()` 异步上下文统一覆盖主链路——`coordinator`（拆题）、`modeler`（建模）、`coder`（逐章节代码手）、`code_exec`（单次代码执行）、`writer`（逐章节写作）、`save`（保存成稿与校验）、`export`（成稿导出）。进入写 `start`，正常退出写 `end`，异常写 `fail` 后原样抛出；`record_retry()` 记录 LLM 重试与代码反思重试；`record_stage_result()` 供不走上下文的场景（如代码执行失败但不抛异常）直接记结果。
3. **轨迹文件**：事件逐行追加到 `project/work_dir/{task_id}/trace.jsonl`；工作目录不存在或写盘失败只打 warning 并返回 `False`。`GET /traces?task_id=` 汇总为阶段视图（每阶段 `status` / `duration_ms` / `attempts` / `errors`），并给出整体 `status`（`failed` 优先，其次 `running`，否则 `success`）、`retries` 与错误明细（最多 20 条）。
4. **用量与成本**：`LLM.chat` 与记忆压缩用的 `simple_chat` 在响应返回后从 litellm `usage` 取 `prompt_tokens` / `completion_tokens` / `total_tokens`，按 Agent 与阶段累计，同时追加一条 `usage` 轨迹事件；任务收尾写 `usage.json`。成本按 `PRICE_PROMPT_PER_1K` / `PRICE_COMPLETION_PER_1K` 估算（币种自定），两项都为 0（默认）时只统计 token，`cost` 与 `price` 为 `null`。
5. **健康检查**：`GET /healthz` 用 `RedisManager.ping(HEALTHZ_REDIS_TIMEOUT)` 探测 Redis，并逐角色返回 `model` / `api_key_configured` / `base_url_configured` / `configured`；Redis URL 会去掉账号密码。任一依赖缺失 `status=degraded`，但仍返回 HTTP 200，便于探针区分「进程活着」与「依赖就绪」。

## 9. 已知不一致（待后续处理）

- CoderAgent 在“超过重试次数 / 对话轮次”分支返回字符串而非 `CoderToWriter`，调用方若取 `.code_response` 会抛 `AttributeError`。
- `/open_folder` 在 Linux 使用 `open` 命令，容器/服务器环境下不可用。
- `get_config_template` 仅实现 `CHINA`，`AMERICAN` 回退并告警（产品取舍未定）。
- 视觉摘要链路以 mock 的 OpenAI 兼容响应验证，沙箱无 `DASHSCOPE_API_KEY`，真实 Qwen-VL 调用质量与耗时未验证。
- pdf/docx 内嵌图片只接受 png/jpg/jpeg（按 PIL 嗅探），emf/wmf 等矢量图跳过；扫描版 pdf 没有文本层时，题目内容完全依赖视觉摘要。
- 视觉摘要按内容 hash 缓存在进程内（上限 256 条），多 worker 部署时同一图片可能在不同进程各调用一次。
- 导出链路：沙箱无 xelatex，PDF 编译用例跳过，`res.tex` 只做了文本级断言，未做真实 TeX 编译验证；`res.md` 中若出现 `/static/<task_id>/` 绝对地址，docx 转换仍按 pandoc 原行为处理（tex 会先本地化路径）。
- 官方 LaTeX / Word 模板文件均不入库，需要使用者通过 `LATEX_TEMPLATE` / `DOCX_REFERENCE_DOC` 指向本地文件。
- 可观测性：`trace.jsonl` 只追加不轮转，长任务或反复重试会持续增长；用量汇总在进程内累计（多 worker 时各进程独立），跨进程/重启后以最后一次落盘的 `usage.json` 为准；日志仍是文本行，未接 JSON sink 或外部指标平台；`GET /track` 仍为空占位，用量查询请用 `GET /traces` 的 `usage` 字段。
