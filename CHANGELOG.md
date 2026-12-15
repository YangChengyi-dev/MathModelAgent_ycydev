# 变更记录

格式参考 Keep a Changelog；版本号与提交哈希对应仓库本地提交。

## [Unreleased]

### 可观测性：结构化日志、任务轨迹与用量统计（2026-12）

- `94c549c` feat(observability): 新增 [app/utils/observability.py](../backend/app/utils/observability.py)——`log_event` 输出单行结构化日志（`task_id`/`agent`/`stage`/`subtask`/`status`/`duration_ms`/`error`，空值省略、含空白值加引号，控制台仍可读）；`stage_scope` 异步上下文统一记录阶段 `start`/`end`/`fail` 与耗时，异常原样抛出；`record_stage_result`/`record_retry` 覆盖代码执行与重试；`trace.jsonl` 按行追加 JSON，写失败只告警；`UsageTracker` 按 Agent 与阶段汇总 token，新增 `PRICE_PROMPT_PER_1K`/`PRICE_COMPLETION_PER_1K` 估算成本（默认 0 = 只统计 token），`save_usage`/`load_usage` 读写 `usage.json`；`summarize_trace` 汇总阶段状态、重试次数、错误明细与用量。
- `b01ffe5` feat(observability): 主链路接入——`llm.py` 每次调用记录 usage 与重试事件（`simple_chat` 记 `SystemAgent`），`workflow.py` 用 `stage_scope` 覆盖 `coordinator`/`modeler`/`coder`/`writer`/`save` 并落 `usage.json`，`coder_agent.py` 记录 `code_exec` 单次执行耗时与失败摘要，`modeling_router.py` 导出纳入 `export` 阶段；WebSocket 与 Redis 消息结构不变。
- `38f494f` feat(api): 新增 [app/routers/health_router.py](../backend/app/routers/health_router.py) `GET /healthz`（Redis 连通性 + 五组模型配置是否存在，密钥只以布尔值体现，Redis URL 脱敏，依赖缺失返回 `status: degraded` 但保持 200）；`files_router` 新增 `GET /traces?task_id=`（阶段耗时/状态/重试/错误/usage，轨迹未生成时 `status: pending`，风格同 `/exports`）；`RedisManager` 增加 `ping()`。
- `39cfd63` test(observability): 新增 [app/tests/test_observability.py](../backend/app/tests/test_observability.py)（25 项），覆盖日志字段、trace 写入与损坏行容忍、阶段计时与失败事件、用量汇总与成本估算、`/healthz`（Redis 用 mock 模拟不可用）与 `/traces`。
- 文档：`docs/architecture.md` 新增「可观测性」章节与 `/healthz`、`/traces`、`trace.jsonl`、`usage.json` 契约；`docs/deploy.md` 与 `backend/.env.dev.example` 补充单价与健康检查超时配置。
- 未新增依赖：结构化日志复用已有 `loguru`，用量取自 litellm 响应，成本为本地按单价计算。

### LaTeX 导出：markdown → tex（ctexart）（2026-12）

- `e95f62c` feat(export): 新增 [app/utils/export_utils.py](../backend/app/utils/export_utils.py)，按 `EXPORT_FORMATS`（默认 `md,docx`，与改造前一致，可选 `md`/`docx`/`tex`/`pdf`）编排成稿导出；`res.md` 经 pypandoc 转 `ctexart` standalone（`--number-sections`、关闭 `auto_identifiers`），保留行内/独立公式、图片与表格；图片地址统一本地化为产物目录相对路径（`/static/<task_id>/`、绝对 URL、本地绝对路径 → 文件名）。`LATEX_TEMPLATE` 可选官方模板（缺失回退默认并告警，模板不入库）；`pdf` 需要环境有 `xelatex`，缺失时 skipped 并提示安装 `texlive-xetex`/`texlive-lang-chinese`；单步失败只记 warning，不影响 md/docx。`md_2_docx` 增加可选 `work_dir` 参数，默认行为不变。
- `7569476` feat(api): `run_modeling_task_async` 改为调用 `export_documents`，产物写 `exports.json`；`POST /modeling` 返回体新增 `exports`（含 tex 地址）；新增 `GET /exports?task_id=` 查询各格式实际状态，任务未完成时返回 `pending` 计划。
- 未新增依赖：复用已有 `pypandoc`；PDF 编译仅调用系统 `xelatex`，不打包 TeX。

### 图像阶段 C：接入 Qwen-VL 视觉摘要（2026-12）

- `297da79` feat(vision): 新增 `app/tools/vision.py`，经 litellm 调用 Qwen-VL（DashScope OpenAI 兼容模式，无前缀自动补 `openai/`）；新增 `VISION_MODEL`（默认 `qwen-vl-plus`）/`VISION_API_KEY`/`VISION_BASE_URL` 与 `VISION_MAX_IMAGES`/`VISION_MAX_RETRIES`/`VISION_TIMEOUT`；`vision_configured()` 改为模型与 Key 同时存在才为真，未配置时保持「人工图片说明」回退。摘要按内容 sha256 去重并写进程内缓存，失败按配置重试，状态 `success/failed/unconfigured/skipped`。
- `297da79` feat(attachments): pdf（`pypdf` 的 `page.images`）与 docx（`word/media`）内嵌图片统一登记，记录 `source`/`page`/`content_hash`，单文件上限 20 张，不支持格式（emf/wmf）跳过；视觉摘要优先于占位提示进入【题目图片】上下文，用户说明优先且不再调用视觉模型。
- `cd703eb` feat(api): `/attachments/parse` 与 `/modeling` 接入视觉摘要：提交前解析即触发（同一图片缓存复用，只调用一次），摘要落盘 `attachments.json`，随 `ques_all` 进入拆题、建模与写作上下文；`warnings` 透出视觉失败原因。
- `c34846a` feat(frontend): 附件卡片显示图片来源（独立上传 / PDF 第 N 页 / DOCX 内嵌）与视觉状态，摘要预填为可编辑文本；提交时只发送用户实际改过的说明，避免重复计费。
- 未新增依赖：复用已有 `litellm`、`pypdf`、`Pillow`（matplotlib 传递依赖）。

### 图像阶段 B：题目解析与图片通道（2026-12）

- `614a30c` feat(attachments): 新增 `app/tools/attachment_parser.py`——pdf(pypdf)/docx(标准库)/md/txt 抽取正文，png/jpg 落盘登记并启发式分类 `diagram`/`photo`/`unknown`，生成 `attachments.json`；解析失败只记状态不阻断。新增依赖 `pypdf>=7.2.0`（纯 Python），docx 不引入 python-docx。
- `fd866c9` feat(api): 新增 `POST /attachments/parse`（提交前解析预览）；`POST /modeling` 新增 `image_descriptions` 表单字段，附件正文与图片说明追加到题目上下文，图片缺说明且未配置视觉模型时在 `warnings` 中明确提示；纯文本题目路径不变。
- `9e096c5` feat(frontend): 上传白名单扩展为 `.pdf/.docx/.md/.txt/.png/.jpg`，附件列表展示解析状态与图片分类，图片逐张填写文字说明，告警不再静默。

### 论文确定性（2026-12）

- `f36c3c0` refactor(sections): 章节顺序收敛到 `backend/app/config/md_template.toml` 的 `section_order`，`core/flows.py` 与 `models/user_output.py` 统一从 `app/config/sections.py` 派生；`get_config_template` 剔除该键，`/writer_seque` 与写作提示词输出保持不变。
- `23ab6ab` feat(images): Coder 新增 `record_image_captions` 工具回传真实图题，`CoderToWriter` 增加 `image_captions`，`ImageRegistry.register` 优先使用真实图题、缺失回退文件名；附带修复 `CoderToWriter` 字段名不匹配导致 `code_response` 恒为 `None`。
- `a4ddf42` feat(docx): 新增配置项 `DOCX_REFERENCE_DOC`，`md_2_docx` 支持 pypandoc `--reference-doc`；模板缺失时 warning 并回退原有导出；官方模板不入库。
- `9b7f704` feat(validate): 新增 `app/core/paper_validator.py`，`res.md` 生成后校验图片引用、章节齐全、公式与表格为空，问题写入 `validation.json` 与日志，不中断任务。

### 协作基座（2026-12）

- `docs/architecture.md`：模块边界与 HTTP / WebSocket / Redis / A2A 契约，引用真实文件路径。
- `CONTRIBUTING.md`：分支与提交规范、组件级 scope、验证命令、文档同步要求。
- `.cursor/rules`：路由文件名与消息字段同步为实际实现。

### 跨设备部署（2026-12）

- `c249835` feat(deploy): 前端生产镜像改为多阶段构建（pnpm build → nginx），nginx 单端口同源反代 `/api`、`/ws`、`/static`，含 SPA fallback、WebSocket Upgrade 与上传体积限制。
- `137652e` fix(deploy): 拆分开发/生产编排，修复 `frontend.env_file` 指向不存在文件导致的 `docker compose up` 失败，补 Redis healthcheck。
- `7345f38` feat(deploy): `SERVER_HOST`、CORS、前端 API/WS 基址全部可由环境变量覆盖，默认走同源相对路径。
- `bd0c496` docs(deploy): 新增 `docs/deploy.md`（单机 compose、本地开发、环境变量清单、常见错误）。

### P0 缺陷修复（2026-12）

- `39cb3e6` fix(P0-1,P0-2): 代码结果按 section 回写写作输入；引入图片注册表 `images.json`，Writer 只能从注册表选图，缺失图片写 TODO 注释并告警。
- `745b946` fix(P0-5): 前端不再强制上传附件，补「本题无数据文件」分支，上传/请求错误不再静默。
- `f78d6e6` fix(P0-8): 写作提示词改用 `FormatOutPut.value` 并补充中英文格式说明。
- `ae2f70d` fix(P0-7): 未支持的竞赛模板显式回退 `CHINA` 并 warning，前端模板选项真正透传。
- `1382cdb` fix(P0-3): compose 下 `REDIS_URL` 指向 `redis` 服务，补 healthcheck 与启动自检日志。
- `30b41b2` fix(P0-4): 去掉跨设备访问写死的 `localhost`，静态资源输出 `/static` 相对地址，CORS 可配置。
- `6b2d390` fix(P0-6): `/config` 返回实际生效的模型角色与运行参数，删除已失效的 DEEPSEEK 字段读取。

### 不兼容变更

- 无。WebSocket 事件与 Redis 消息结构未改动；`/writer_seque` 返回内容与改动前一致。
- 新增可选环境变量 `DOCX_REFERENCE_DOC`（默认空 = 原导出行为）；`VISION_MODEL` 默认值由空改为 `qwen-vl-plus`，但只有同时配置 `VISION_API_KEY` 才会启用视觉模型，未配置时行为与上一版一致；另有 `VISION_BASE_URL`（默认 DashScope 兼容地址）、`VISION_MAX_IMAGES`、`VISION_MAX_RETRIES`、`VISION_TIMEOUT`，无需迁移。
- 可观测性为纯增量：新增可选环境变量 `PRICE_PROMPT_PER_1K` / `PRICE_COMPLETION_PER_1K`（默认 0，只统计 token 不估算成本）与 `HEALTHZ_REDIS_TIMEOUT`（默认 2s）；新增 `GET /healthz`、`GET /traces` 与产物 `trace.jsonl` / `usage.json`，既有 HTTP / WebSocket / Redis 消息结构不变。
- 新增可选环境变量 `EXPORT_FORMATS`（默认 `md,docx`）、`LATEX_TEMPLATE`、`LATEX_ENGINE`、`LATEX_TIMEOUT`，默认值下产物与上一版一致。
- `/modeling` 返回体新增 `attachments` / `warnings` / `vision_configured` / `exports` 字段，旧前端忽略即可；`attachments` 元素新增 `source`/`page`/`vision_*` 字段，旧前端忽略即可。
- 新增 `GET /exports?task_id=` 接口；WebSocket 与 Redis 消息结构未改动。

### 已知问题

- `app/tests/test_common_utils.py::test_split_footnotes` 为改造前既有失败（`split_footnotes` 不清理正文中的内联 `[^1]` 标记），未在本次范围内修复。
- CoderAgent 超限分支返回字符串而非 `CoderToWriter`，调用方取 `.code_response` 会异常（见 `docs/architecture.md` 第 8 节）。
- 美赛（`AMERICAN`）模板尚未实现，服务端回退 `CHINA`。
- 视觉摘要仅以 mock 的 OpenAI 兼容响应验证（沙箱无 `DASHSCOPE_API_KEY`，真实 Qwen-VL 调用跳过），成图质量的真实效果待有 Key 环境复核。
- 内嵌图片只支持 png/jpg/jpeg（PIL 嗅探），emf/wmf 跳过；扫描版 pdf 无文本层时完全依赖视觉摘要。
- 视觉摘要缓存为进程内内存（上限 256 条），多 worker 部署时同一图片可能各调用一次。
- 沙箱无 xelatex：PDF 编译用例自动 skip，`res.tex` 仅做文本级断言（ctexart/公式/图片/表格），未做真实 TeX 编译验证；官方 LaTeX 模板需通过 `LATEX_TEMPLATE` 指向本地文件，不入库。
