# MathModelAgent 存量梳理与改造方案

> 文档性质：存量代码梳理 + 分阶段改造规划（架构评审稿）
> 代码基线：`MathModelAgent_ycydev` / `main` / commit `6322755`（当前工作分支 `trae/agent-8f9684c383e78f49`，工作区干净）
> 审阅范围：`backend/app/**`、`frontend/src/**`、`docker-compose.yml`、两个 Dockerfile、`.env.*.example`、`pyproject.toml`、`package.json`、`md_template.toml`、`docs/`、`.cursor/rules/`
> 说明：本文所有结论均来自静态阅读（行号以基线 commit 为准）。当前环境未安装 pydantic/fastapi 等依赖，凡涉及运行时行为的推断均已标注「需实测确认」。

---

## 0. 结论速览

1. **主链路是可运行的单体闭环**：`/modeling`（或 `/example`）→ Coordinator 拆题 → Modeler 建模 → Coder 在本地 Jupyter 里写/跑代码 → Writer 分节写论文 → `res.md` → `res.docx`。四个 Agent 之间通过 Pydantic 模型（`backend/app/schemas/A2A.py`）交接，进度通过 Redis pub/sub + WebSocket 推到前端。
2. **当前只支持「纯文本题目 + 数据文件」**：`Problem.ques_all` 是字符串（`backend/app/schemas/request.py:10-14`），上传文件被原样落盘不做类型解析（`backend/app/routers/modeling_router.py:68-93`），全仓 **没有任何** 图像解析 / OCR / 视觉模型 / tikz 代码（全仓 grep `tikz|vision|ocr` 无命中）。作者所说的 tikz 与人工描述属于仓库外的人工流程。
3. **「无视觉模型也能跑」这件事，卡点不在模型而在输入与前端**：前端提交时**强制要求至少上传一个文件**（`frontend/src/components/UserStepper.vue:91-93`），上传白名单只有 `.txt/.csv/.xlsx`（同文件 `:157`）；后端其实已支持无附件（`modeling_router.py:94-95`）。先修这一处，无图像题目立刻可跑。
4. **跨设备不可用的根因是「localhost 写死在三个地方」**：前端 `VITE_API_BASE_URL/VITE_WS_URL`（`frontend/.env.example:1-2`）、后端拼图片 URL 的 `SERVER_HOST`（`backend/app/config/setting.py:49`、`backend/app/utils/common_utils.py:79-85`）、CORS 白名单（`.env.dev.example:44`）。另有一条 docker 开箱即错的配置：`REDIS_URL=redis://localhost:6379/0`（`.env.dev.example:42`）在容器内必然连不上 compose 的 `redis` 服务。
5. **论文链路是「提示词模板 + 字符串拼接」，不是文档模板**：`md_template.toml` 是给 LLM 的写作提示，章节标题由 LLM 自己写；`res.md` 的拼接顺序在 `Flows` 和 `UserOutput` 两处各自硬编码；docx 导出只是 `pypandoc` 一次转换，没有 `--reference-doc`，官方 Word 模板样式不会生效。
6. **存在 3 个会直接打断流程的功能性缺陷**（详见 1.4）：`/config` 读取已不存在的 `DEEPSEEK_MODEL` 字段；`comp_template=AMERICAN` 会返回 `None` 模板；Writer 提示词里把枚举对象格式化成了字面量 `FormatOutPut.Markdown`。
7. **图片引用链路有已知缺陷且作者已标注**：`backend/app/core/workflow.py:145` 写着 `TODO: 图片引用错误`；Writer 只拿到文件名列表（`writer_agent.py:59-65`），模型自由拼文件名，产物中会出现指向不存在文件的链接。
8. **代码里存在大量「写了但没接线」的基础设施**：`DataRecorder`（token/成本统计）、`section_output`（分段代码输出）、`app/tools/base.py` 工具框架、`Settings.from_env`、`Flows.set_flows/get_seq` 全部无调用方。因此当前**没有可观测性**：没有 token 成本、没有任务状态、没有失败原因留痕。
9. **依赖清单与代码不一致**：`celery`、`semanticscholar`、`aiofile`、`httpx`、`websocket` 未见 import；`rich`、`requests` 被代码使用但未声明；README 宣称支持 daytona（`README.md:29`）但代码只有 e2b/local 两种解释器。
10. **版本管理几乎为零**：仓库只有 1 个 commit（`6322755`），无分支策略/提交规范/发布 tag；`.cursor/rules` 已与实现漂移（规则写 `ws.py`、消息字段 `type`，实现是 `ws_router.py`、`msg_type`）。

**建议的执行顺序**（详见第 7 节）：先冻结基线并修 3 个功能性缺陷 → 落地 Git 规范与飞书文档骨架（零代码风险）→ 部署同源化（跨设备最小闭环）→ 论文链路确定性化 → 图像能力三阶段 → LaTeX 导出。

---

## 1. 现状：端到端调用链、数据流与代码资产

### 1.1 一次任务的完整链路

| 步骤 | 代码位置 | 输入 → 输出 | 外部依赖 |
| --- | --- | --- | --- |
| 1. 创建任务 | `backend/app/routers/modeling_router.py:56-105` | 表单 `ques_all` + `files` → `task_id` | 无 |
| 2. 落盘 | `modeling_router.py:64-93`；`backend/app/utils/common_utils.py:21-32` | 文件按原文件名写入 `project/work_dir/<task_id>/` | 无 |
| 3. 注册任务态 | `modeling_router.py:98`；`backend/app/services/redis_manager.py:28-32` | `task_id:<id>` 写入 Redis（TTL 36000s） | Redis |
| 4. 后台执行 | `modeling_router.py:102-135` | `asyncio.create_task` + `wait_for(3600)` | 无 |
| 5. 拆题 | `backend/app/core/workflow.py:46-53` → `backend/app/core/agents/coordinator_agent.py:20-53` | `ques_all` → `{title, background, ques_count, ques1..N}` | LLM |
| 6. 建模 | `workflow.py:65-67` → `agents/modeler_agent.py:22-49` | 问题 JSON → `{eda, ques1..N, sensitivity_analysis}` 方案文本 | LLM |
| 7. 建解释器 | `workflow.py:76-83`；`backend/app/tools/interpreter_factory.py:10-42` | 有 `E2B_API_KEY` 走 E2B，否则本地 kernel | Jupyter kernel / E2B |
| 8. 建 Agent | `workflow.py:98-113` | Coder(budget: `MAX_CHAT_TURNS/MAX_RETRIES`)、Writer | 无 |
| 9. 逐节求解 | `workflow.py:118-157` → `agents/coder_agent.py:39-203` | 每节：LLM 生成代码 → kernel 执行 → 失败反思重试 | LLM + kernel |
| 10. 逐节写作 | `workflow.py:136-157` → `agents/writer_agent.py:38-141` | 代码结果 + 本节图片名 → Markdown | LLM + OpenAlex |
| 11. 汇总写作 | `workflow.py:166-179`；`backend/app/core/flows.py:61-73` | 摘要/重述/分析/假设/符号/评价 | LLM |
| 12. 落盘结果 | `backend/app/models/user_output.py:134-160` | `res.json` + `res.md`（含参考文献脚注） | 无 |
| 13. docx 导出 | `routers/modeling_router.py:143` → `utils/common_utils.py:89-109` | `res.md` → `res.docx` | pandoc（pypandoc-binary） |
| 14. 实时进度 | `redis_manager.py:62-83`；`backend/app/routers/ws_router.py:11-66`；`frontend/src/stores/task.ts:15-26` | Redis 频道 `task:<id>:messages` → WS `/task/<id>` | Redis + WS |

补充：消息同时**双写**磁盘 `logs/messages/<task_id>.json`（`redis_manager.py:34-60`），但没有任何接口读取它 —— 这是现成的「任务审计」原料，可以直接复用。

### 1.2 产物与目录约定

| 产物 | 位置 | 生成者 |
| --- | --- | --- |
| 代码 notebook | `project/work_dir/<id>/notebook.ipynb` | `backend/app/tools/notebook_serializer.py:52-91` |
| 结构化结果 | `project/work_dir/<id>/res.json` | `user_output.py:155-156` |
| 论文 Markdown | `project/work_dir/<id>/res.md` | `user_output.py:158-160` |
| 论文 Word | `project/work_dir/<id>/res.docx` | `common_utils.py:101-107` |
| 图片 | `project/work_dir/<id>/*.png` | Coder 生成（提示词要求保存到工作目录） |
| 静态访问 | `/static/<task_id>/<file>` | `backend/app/main.py:48-52` |

注意：`main.py:50` 用的是相对路径 `project/work_dir`，`StaticFiles` 在**导入期**就会检查目录存在，因此后端必须在仓库 `backend/` 目录下启动，否则启动即失败。

### 1.3 依赖与配置矩阵

| 能力 | 实现 | 配置项 | 备注 |
| --- | --- | --- | --- |
| LLM 接入 | `litellm.acompletion`（`backend/app/core/llm/llm.py:74-90`） | 每个 Agent 一组 `*_API_KEY/_MODEL/_BASE_URL`（`setting.py:21-39`） | 无视觉模型槽位 |
| LLM 路由 | `backend/app/core/llm/llm_factory.py:11-40` | 同上 | 固定 4 个角色，无「能力标签」 |
| Redis | `redis.asyncio`（`redis_manager.py:18-26`） | `REDIS_URL`、`REDIS_MAX_CONNECTIONS` | 强依赖，连不上则 `/modeling` 失败 |
| 本地执行 | `jupyter_client`（`backend/app/tools/local_interpreter.py:26-33`） | 无 | 中文字体列表在 `local_interpreter.py:44-52` |
| 云端执行 | `e2b_code_interpreter`（`backend/app/tools/e2b_interpreter.py:40-51`） | `E2B_API_KEY` | 有 key 即**强制**走远程（`interpreter_factory.py:18-23`） |
| 文献 | OpenAlex REST（`backend/app/tools/openalex_scholar.py:52-161`） | `OPENALEX_EMAIL`（必填，否则抛错 `:73-76`） | 用同步 `requests` 混在 async 流程里 |
| 导出 | `pypandoc`（`common_utils.py:89-109`） | 无 | `--mathml` + `--resource-path` |
| 前端 | Vue3 + Vite dev server | `VITE_API_BASE_URL`、`VITE_WS_URL` | 硬编码 localhost |
| 编排 | `docker-compose` 三服务 | `.env.dev`、`.env.development` | 见第 3 节 |

### 1.4 缺陷、重复实现、死代码与配置漂移清单

#### P0：会打断主流程或上线即错

| 编号 | 问题 | 证据 | 影响 |
| --- | --- | --- | --- |
| P0-1 | Writer 图片引用不可靠，作者已标 TODO | `core/workflow.py:145`；`agents/writer_agent.py:59-65`；图片来自目录 diff（`tools/local_interpreter.py:195-210`） | 论文里出现坏图/错图，res.md 与 docx 同时受影响 |
| P0-2 | Writer 拿到的「代码输出」永远为空 | `Flows.get_writer_prompt` 调 `code_interpreter.get_code_output(key)`（`core/flows.py:91`），但 `add_content` 全仓无调用方（`tools/base_interpreter.py:69-76`） | 写作阶段丢失运行结果，只能依赖 Coder 的自然语言总结 |
| P0-3 | docker-compose 开箱即错 | `.env.dev.example:42` 的 `REDIS_URL=localhost` vs `docker-compose.yml:23` 注释要求 `redis://redis:6379/0`；`/modeling` 第一步就写 Redis（`modeling_router.py:98`） | 按 README 快速开始，提交任务直接 500 |
| P0-4 | 跨设备访问必坏 | `frontend/.env.example:1-2`；`setting.py:49`；`common_utils.py:79-85`；`.env.dev.example:34,44` | 其他设备的浏览器把 `localhost` 解析到自己，API/WS/图片全断 |
| P0-5 | 前端强制上传文件 | `frontend/src/components/UserStepper.vue:91-93`、`:157` | 无数据、纯文字题目无法提交；这是「先用便宜无视觉模型跑不涉及图像的题」的第一道墙 |
| P0-6 | `/config` 接口 500 | `routers/common_router.py:18-19` 读取 `settings.DEEPSEEK_MODEL`，`setting.py:18-56` 已无该字段（`extra="allow"` 下访问未定义字段抛 `AttributeError`） | 前端/调试面板调它即报错（**需实测确认**） |
| P0-7 | 美赛模板拿到 `None` | `utils/common_utils.py:45-48` 只处理 `CHINA`；`schemas/enums.py:4-7` 声明了 `AMERICAN`；`frontend/src/apis/submitModelingApi.ts:15` 还写死 `CHINA` | 选美赛 → `config_template["firstPage"]` TypeError；前端选项形同虚设 |
| P0-8 | 写作提示词泄漏枚举字面量 | `core/prompts.py:135-144`（`{format_output}` 是 `FormatOutPut.Markdown` 的 `str()`） | LLM 收到「Strictly adhere to FormatOutPut.Markdown formatting templates」 |

#### P1：稳定性、契约与安全

| 编号 | 问题 | 证据 |
| --- | --- | --- |
| P1-1 | Coder 失败路径返回 `str` 而非 `CoderToWriter`，上层立刻 `AttributeError` | `agents/coder_agent.py:188-194`（对比 `:181-186`） |
| P1-2 | 后台任务无异常兜底，失败后前端无「失败」信号，只能等 WS 超时 | `routers/modeling_router.py:102-135`（无 try/except，`wait_for` 超时直接抛） |
| P1-3 | `open_folder` 在**服务器**上执行 `explorer/open` | `routers/files_router.py:19-31`；容器内必失败，且是危险接口 |
| P1-4 | WS 用 0.1s 轮询 `pubsub.get_message`，每连接一个轮询循环 | `routers/ws_router.py:37-51` |
| P1-5 | 任务无状态机、无失败原因、无历史列表 | `redis_manager.py:28-32` 只有一个 key；`logs/messages/*.json` 无人读 |
| P1-6 | 图片以 base64 直接推前端 | `local_interpreter.py:89-110`；大图会造成 WS 消息膨胀 |
| P1-7 | `E2B_API_KEY` 一旦配置就强制远程，无法按任务选择 | `tools/interpreter_factory.py:18-23`（调用处 `workflow.py:77-83` 显式传 `kind="local"` 也被覆盖） |
| P1-8 | OpenAlex 同步请求阻塞事件循环；未配置 `OPENALEX_EMAIL` 时抛错，被 Writer 捕获后该节正文退化为「搜索文献失败」文本 | `tools/openalex_scholar.py:73-76`、`:88`；`agents/writer_agent.py:110-117` |
| P1-9 | `Settings` 在导入期强校验全部必填项，且 `.env.dev` 被 gitignore | `setting.py:52-56`、`backend/.gitignore:5-6` |
| P1-10 | 前端「人工介入」入口是空壳（输入框不发消息） | `frontend/src/components/ChatArea.vue:16-22` |

#### 重复实现

| 重复点 | 位置 A | 位置 B | 说明 |
| --- | --- | --- | --- |
| 章节顺序 | `core/flows.py:11-24`、`:131-144` | `models/user_output.py:31-46`；标题文案在 `config/md_template.toml` | 三处不同源，改结构必漏 |
| 引用/脚注处理 | `utils/common_utils.py:112-120`（`split_footnotes`） | `models/user_output.py:67-132`（UUID 替换 + 编号 + 追加参考文献） | 两套正则，语义不同 |
| 分段输出存储 | `tools/base_interpreter.py:63-76`（`section_output`） | `tools/notebook_serializer.py:12,64-68,100-113`（`segmentation_output_content`） | 两套都没人读 |
| 图片清单 | `local_interpreter.py:195-210`（目录 diff） | `e2b_interpreter.py:284-304`（沙箱文件列表 + 自减） | E2B 版本 `self.created_images` 未初始化，风险更高 |
| 模板文件 | `config/md_template.toml`（生效） | `config/template.md`（未加载，`load_markdown` 无调用方） | 两份内容高度相似 |

#### 死代码 / 未接线

- `Flows.set_flows`、`Flows.get_seq`（`core/flows.py:11-24,131-144`）
- `Settings.from_env`、`Settings.get_deepseek_config`（`config/setting.py:58-69`）
- `DataRecorder` 整类（`utils/data_recorder.py`）：仅被 `UserOutput.__init__` 接收参数（`user_output.py:11,24`），`workflow.py` 从不实例化；内部 `from utils.RichPrinter import` 路径也是错的（`:68`）
- 工具框架 `app/tools/base.py` + `app/schemas/tool_result.py`
- `ws_manager.broadcast`（`services/ws_manager.py:21-24`）
- `LocalCodeInterpreter.restart_jupyter_kernel` / `send_interrupt_signal`（`tools/local_interpreter.py:218-231`），无任何 API 触发
- `common_router.track` 空实现（`routers/common_router.py:33-37`）
- 前端：`pages/test/*`、`pages/example/[id].vue`（引用了不存在的图片资源，且未注册路由，见 `router/index.ts:6-24`）、`components/Files.vue`、`VersionSwitcher.vue`、`SearchForm.vue`、`assets/jupyter copy.json`、`src/mock/*.json`
- 登录页/登录表单是组件库模板占位（`pages/login/index.vue`、`components/LoginForm.vue`），无任何鉴权逻辑

#### 未引用 / 未声明依赖

| 类型 | 清单 | 证据 |
| --- | --- | --- |
| 声明但未使用 | `celery`、`semanticscholar`、`aiofile`、`httpx`、`websocket` | `backend/pyproject.toml:11,33,8,14,37`；全仓 import 扫描无命中 |
| 使用但未声明 | `rich`（`utils/RichPrinter.py`）、`requests`（`tools/openalex_scholar.py:1`）、`python-dotenv`（仅 `tests/test_e2b.py:6-14` 做了 try/except） | 依赖传递可用，但不可复现 |
| 文档宣称但未实现 | daytona 云端解释器 | `README.md:29` vs `tools/` 仅 local/e2b |

#### 配置与文档漂移

| 漂移点 | 说明 |
| --- | --- |
| 双份模型配置 | `backend/app/config/model_config.toml` 全套 key，但无任何读取代码；实际生效的是 `.env.dev`（`setting.py:52-56`） |
| README「热重载」 | `docker-compose.yml:25` 挂载全量源码，但 `backend/Dockerfile:25` 的 CMD 没有 `--reload` |
| `.cursor/rules` 与实现不符 | 规则引用 `backend/app/routers/ws.py`（实际 `ws_router.py`）、消息字段写 `type`（实际 `msg_type`），见 `.cursor/rules/ws-frontend-backend-interaction.mdc:8,38-44` |
| 测试设施 | `backend/app/tests/` 只有 1 个纯函数单测（`test_common_utils.py`）与 1 个需 E2B key 的用例；`pyproject.toml:41-44` 的 dev 组只有 `ruff`，没有 `pytest` |

---

## 2. 需求一：图像题目与「先用无视觉模型」

### 2.1 现状

- **题目输入方式**：前端一个 `Textarea` 粘贴纯文本（`frontend/src/components/UserStepper.vue:184-190`）；附件只接受 `.txt/.csv/.xlsx`（`:157`），且**必须至少一个**（`:91-93`）。
- **附件处理**：后端按 `file.filename` 原样写入工作目录（`routers/modeling_router.py:68-93`），不解析内容、不区分题目/数据。
- **示例题**：只读取 `questions.txt` 与 `.xlsx/.csv`（`modeling_router.py:32-40` + `utils/common_utils.py:60-75`）；示例目录里的 `*.pdf`、`*.docx`（如 `backend/app/example/example/2025五一杯C题/2025-51MCM-Problem C.docx`）**完全不参与流程**。
- **模型能力**：`LLM.chat` 只构造文本 `messages`（`core/llm/llm.py:54-61`），没有 `image_url`/多模态 content part；模型槽位固定 4 个（`llm_factory.py:11-40`）。
- **输出图片**：Coder 被要求在提示词里把图`savefig` 到工作目录（`core/prompts.py:91-99`）；`get_created_images` 用目录集合差（`local_interpreter.py:195-210`）；Writer 只拿到文件名（`writer_agent.py:59-65`）；kernel 里的图只以 base64 推给前端（`local_interpreter.py:89-110`），**不给模型看**。
- **tikz**：仓库内无任何 tikz 相关代码，属于作者离线人工流程。

### 2.2 根因

1. **输入契约是单模态的**：`Problem.ques_all: str` + `files: list[UploadFile]`，没有「题目图片」「题目附件类型」的概念（`schemas/request.py:10-14`）。
2. **LLM 封装层只做文本**：所有模型调用共用 `LLM.chat`，没有「按内容类型选择模型」的路由层。
3. **前端把「有数据文件」当成前置条件**，导致最小可用场景（纯文字题）反而走不通。
4. **图片语义未区分**：输入题目图与输出结果图都只是一个文件名，缺少清单（谁生成、属于哪节、描述是什么），所以写作阶段只能猜。
5. **没有降级设计**：视觉能力缺失时没有「文本替代路径」，只能整任务失败。

### 2.3 改造方案（三阶段，按风险从低到高）

#### 阶段 A：文本题闭环 + 图片「人工描述」通道（低风险，先做）

| 动作 | 落点 | 说明 |
| --- | --- | --- |
| A1 允许无附件提交 | `UserStepper.vue:91-93`；后端无需改（`modeling_router.py:94-95` 已兼容） | 前端加「本题无数据文件」分支；提示语与错误文案同步 |
| A2 输入归一化 | 新增 `backend/app/tools/problem_ingest.py` | `ingest(text, files) -> {problem_text, data_files, images, warnings}`；PDF 用 `pypdf` 抽文本；docx 用 `python-docx`；扫描件（无文本层）标记 `needs_vision=true` |
| A3 图片描述清单 | 新增 `work_dir/input/problem_images.json` | 结构：`[{id, file, kind, description, source}]`，`source` 取 `human` / `ocr` / `vision`；无视觉时由用户在「图片描述编辑器」里写自然语言（沿用作者原来的工作方式，但把描述变成结构化产物） |
| A4 注入拆题提示 | `core/workflow.py:46-48`、`core/prompts.py:4-26` | Coordinator 的输入从 `ques_all` 变成「题面文本 + `【图N】` 占位 + 图N 描述」；提示词明确「不得臆造图中数值」 |
| A5 能力路由（开关先行） | `config/setting.py` 增加 `IMAGE_MODE`（取值 `off` / `describe` / `vision`） | `off`、`describe` 全部走现有文本模型；先把开关和降级链路打通 |

> A3 是本方案的关键取舍：**不要求模型看图，也要求系统知道「这里有一张图、它讲什么」**。这既能让便宜模型跑不涉及图像的题，也能让带图题在无视觉时产出「可用但保守」的论文。

#### 阶段 B：视觉模型可选路由（中风险）

| 动作 | 落点 | 说明 |
| --- | --- | --- |
| B1 新增视觉模型配置 | `setting.py:21-51` 增加 `VISION_API_KEY/VISION_MODEL/VISION_BASE_URL`；`llm_factory.py` 增加 `get_vision_llm()` | 缺 key 时该槽位为 `None`，不参与启动校验 |
| B2 多模态调用 | `core/llm/llm.py` 增加 `chat_with_images(history, images)` 或在 `chat` 内支持 content list | litellm 支持 `{"type":"image_url","image_url":{"url":"data:image/png;base64,..."}}`；保持 `chat` 签名向后兼容 |
| B3 图片分类与描述 | 新增 `backend/app/tools/image_understanding.py` | `classify(path)` 返回 `{kind, has_text_layer, need_vision}`，`kind` 取 `chart` / `diagram` / `formula` / `table` / `photo` / `other`：先规则（尺寸/长宽比/边缘密度/是否含坐标轴文字），再可选 OCR；`describe(path)` 优先视觉模型，退化到 OCR + 模板 |
| B4 路由策略 | 新增 `backend/app/core/image_router.py`（或 `tools/` 内） | 规则：`off` 只用人工描述；`describe` 视觉优先、失败降级 OCR；`vision` 视觉必用、失败**显式告警并降级**（发 `SystemMessage(type="warning")`，不中断任务） |
| B5 分类结果回灌 | `problem_images.json` 增加 `kind/description/source` | Coordinator/Modeler 按 `kind` 决定是否要求「图形转数学关系」 |

#### 阶段 C：tikz 兜底（可选，默认关闭）

- **是否保留：建议保留，但收敛为「纯数学图形的源码级表达」**，不作为默认路径。
  - 适用：公式推导图、几何示意、坐标系草图（这类图视觉模型描述损耗大，tikz 反而精确）。
  - 不适用：照片、统计图（python 直接画更好）。
- **落点**：`backend/app/tools/tikz_tool.py`：`render(tikz_source) -> png`，内部调 `tectonic`/`latexmk`。
- **触发条件**：`IMAGE_MODE != vision` **且** `classify.kind in {formula, diagram}` **且** 无人工描述。
- **风险与前置**：TeX 工具链会让镜像体积涨几百 MB、失败率高、字体依赖多。建议放在**单独的导出镜像/可选依赖组**，通过 `TIKZ_ENABLED=false` 默认关闭；失败只记录 warning，不阻塞主链路。
- **结论**：tikz 保留为「可不装、装了更好」的能力，绝不能成为跑通流程的必要条件。

### 2.4 影响面

| 层 | 改动点 | 风险 |
| --- | --- | --- |
| 前端 | `UserStepper.vue`（无附件、图片上传、可选描述编辑器） | 低（纯 UI，可灰度：先放开无附件） |
| 后端 API | `schemas/request.py` 增加可选字段；`modeling_router.py` 增加 `problem_images` 落盘 | 低（向后兼容：旧字段不变） |
| 核心流程 | `workflow.py` 拆题前插入 ingest 步骤；`prompts.py` 增加图像段落 | 中（提示词变更会改变输出风格，需要基线对比） |
| LLM 层 | `llm.py` 多模态分支；`llm_factory.py` 视觉槽位 | 中（litellm 各厂商多模态参数差异，需要按 provider 验证） |
| 配置/部署 | 新增 `IMAGE_MODE`、`VISION_*`、`TIKZ_ENABLED` | 低（都有默认值） |
| 依赖 | `pypdf`、`python-docx`、可选 OCR/tectonic | 中（体积与新依赖，需评审） |

### 2.5 验证方式

1. **无附件回归**：把 `backend/app/example/example/2023华数杯C题/questions.txt` 直接粘贴提交（0 文件）→ 任务跑通，`res.md` 完整。
2. **文本题不影响**：三套 example 的基线产物（章节数/图片数/字数）与改造前一致（允许 LLM 措辞差异）。
3. **图片题（无视觉）**：新增 fixture `example/<题>/input/images/*.png` + 人工描述；断言 `problem_images.json` 生成、`res.md` 出现「图N」且引用的文件存在、Writer 未编造图中数值（人工抽查）。
4. **视觉题（有视觉）**：`IMAGE_MODE=vision` + 可用 `VISION_MODEL`，同题对比描述质量与耗时/成本。
5. **降级路径**：故意填错 `VISION_API_KEY` → 任务不中断，WS 收到 warning，产物中图像段落退化为 OCR/人工描述。
6. **tikz**：`TIKZ_ENABLED=false` 时全流程无感知；`true` 且工具链缺失时只有 warning。

---

## 3. 需求二：部署与跨设备访问

### 3.1 现状与具体问题

| 编号 | 问题 | 证据 | 后果 |
| --- | --- | --- | --- |
| D-1 | 前端 API/WS 地址写死 `localhost` | `frontend/.env.example:1-2`；`docker-compose.yml:40-41` | 其他设备打开页面，请求打到「访问者自己的 localhost」 |
| D-2 | 后端图片 URL 用 `SERVER_HOST` 拼绝对地址 | `setting.py:49`；`common_utils.py:79-85`；`.env.dev.example:34` | 论文预览里的图裂；res.md 若经该函数处理也会写成 localhost |
| D-3 | CORS 只放行 localhost | `.env.dev.example:44`；`main.py:39-46` | 换 IP/域名访问被浏览器拦 |
| D-4 | 容器内 Redis 地址错 | `.env.dev.example:42` vs `docker-compose.yml:23` | 首次提交任务 500（P0-3） |
| D-5 | env_file 强依赖本地文件 | `docker-compose.yml:19-20,40-41`；`backend/.gitignore:5-6`；`frontend/.gitignore` | 忘记 `cp` 就 `compose up` 直接报错；README 已提示但易漏 |
| D-6 | 前端跑 Vite dev server | `frontend/Dockerfile:1-15` | 无压缩/无缓存/无生产安全头，且 `5173` 暴露开发端口 |
| D-7 | 后端挂载全量源码但 CMD 无 `--reload` | `docker-compose.yml:25`；`backend/Dockerfile:25` | 「热重载」名不副实；生产环境挂源码是坏习惯 |
| D-8 | 无 healthcheck / restart / 日志轮转 | `docker-compose.yml` 全文 | redis 未就绪时后端启动即报错；崩溃不自动拉起 |
| D-9 | Redis 端口无认证对外映射 | `docker-compose.yml:7-8` | 局域网内可任意读写消息 |
| D-10 | 静态目录依赖 CWD | `main.py:48-52` | 非 `backend/` 目录启动直接崩 |
| D-11 | `open_folder` 在服务端打开资源管理器 | `routers/files_router.py:19-31` | 容器内 500；暴露为公网是危险面 |
| D-12 | 无鉴权（登录页是占位） | `pages/login/index.vue`、`components/LoginForm.vue` | 只能在内网/个人使用 |
| D-13 | 镜像依赖公网 | `docs/md/网络环境极差时的MathModelAgent配置过程.md:120-166` | 弱网环境构建失败（已有社区实践，可文档化） |

### 3.2 最小可行方案（M1：单端口同源，不改业务代码）

目标：**主机 A 起服务，同局域网任意设备/手机浏览器直接可用**。

1. **前端改为生产静态 + 反向代理（同源）**
   - `frontend` 镜像改为两阶段：`pnpm build` → `nginx:alpine`。
   - nginx 配置（新增 `frontend/nginx.conf`）：
     - `/` → `dist`（SPA `try_files ... /index.html`）
     - `/api/` → `http://backend:8000/`（`proxy_pass` 去掉 `/api` 前缀，后端零改动）
     - `/ws/` → `http://backend:8000/`，带 `Upgrade`/`Connection` 头
     - `/static/` → `http://backend:8000/static/`（或直接让后端处理，两者同源即可）
2. **前端环境变量改为相对路径**
   - `VITE_API_BASE_URL=/api`、`VITE_WS_URL` 用 `location.protocol === 'https:' ? 'wss://' : 'ws://'` + `location.host` + `/ws` 推导（或保留 env 但默认 `/ws`）。
   - `utils/markdown.ts:66-78` 里的 `VITE_API_BASE_URL` 同样变成相对路径，图片无需再拼 host。
3. **后端输出改为相对路径优先**
   - `SERVER_HOST` 语义收紧为「仅在需要绝对地址时使用」；`transform_link` 建议改为输出 `/static/<task>/<file>`（同源），彻底摆脱 host 配置。
   - `main.py:48-52` 用 `Path(__file__)` 推导 `project/work_dir` 绝对路径，避免 CWD 依赖。
4. **compose 加固**
   - `redis`：不映射宿主端口（或仅 `127.0.0.1:6379:6379`），加 `healthcheck: redis-cli ping`。
   - `backend`：`depends_on: {redis: {condition: service_healthy}}`、`restart: unless-stopped`、生产 profile 去掉 `./backend:/app` 挂载、只保留 `work_dir` 与 `logs`。
   - `frontend`：`ports: ["80:80"]`（或 `8080:80` 避开宿主占用）。
   - 增加 `env_file` 存在性提示：README + 一个只读脚本 `scripts/check_env.py`（校验必填项与 `REDIS_URL` 形态、`SERVER_HOST` 是否为可达地址）。
5. **跨设备验证清单**（手工，10 分钟）
   - 主机 `ip addr` 取局域网 IP；
   - 设备 B 打开 `http://<host-ip>/` → 提交样例 → 看到实时进度 → 看到论文图片 → 下载 `res.docx`；
   - 手机浏览器同流程（验证响应式与 WS）。
6. **公网暴露（可选，需用户明确同意）**
   - 不建议直接端口映射到公网（无鉴权，D-12）。
   - 需要时可加 `cloudflared` tunnel 或带 Basic Auth 的反代；同时必须补最小鉴权（见第 9 节边界）。

### 3.3 影响面

- 前端构建方式（Dockerfile/nginx/env）与 `utils/request.ts:7`、`utils/websocket.ts`、`utils/markdown.ts`。
- 后端仅两处轻改：静态目录路径、`transform_link` 输出相对路径。
- 部署文档（README 第 91-118 行）需要同步重写；`.env.*.example` 增加注释与默认值。

### 3.4 验证方式

1. `docker compose config` 无警告；`docker compose up -d` 后 `redis/backend/frontend` 均 healthy。
2. `curl -i http://<host-ip>/api/writer_seque` 返回 200（验证反代去前缀）。
3. 设备 B 全流程（上文 5 条）。
4. `docker compose down` 后 `work_dir` 产物仍在（volume 生效）。
5. 弱网场景：按 `docs/md/网络环境极差...` 的镜像替换步骤复现一次构建，确认文档不过期。

---

## 4. 需求三：飞书协作文档

### 4.1 现状

- 仓库只有 README（`README.md:91-181` 部署与产物说明）、`docs/md/tutorial.md`（模型配置）、`docs/md/网络环境极差...`（部署踩坑）、`docs/md/License.md`。
- **没有**：接口契约、模块边界、数据规范、变更记录、评审记录、角色分工。`.cursor/rules/*` 是给 AI 的规则，且已漂移（见 1.4）。
- 结果：前端/后端/数据/经济/数学五个角色只能靠读代码对齐，沟通成本全落在作者身上。

### 4.2 根因

单人 demo 阶段的「知识在代码里」模式，在多人协作时失效：缺少**稳定引用点**（契约、术语、产物规范），每次讨论都要重新解释代码。

### 4.3 改造方案（文档先行，零代码风险）

在飞书知识库建 `MathModelAgent` 空间，固定 7 个目录（每篇一篇文档，链接回仓库路径）：

| 文档 | 内容 | 与代码的锚点 |
| --- | --- | --- |
| 00 总览与术语 | 四 Agent 职责、task 生命周期、产物清单、术语表（EDA/quesN/flow） | 本文 1.1/1.2、`core/workflow.py` |
| 01 架构与边界 | 架构图 + 目录职责 + 明确「不做什么」 | 本文第 1 节、第 9 节 |
| 02 接口契约 | REST（`/modeling`、`/example`、`/files`、`/writer_seque`、`/config`）、WS 消息 schema、错误语义、产物格式（res.md 章节与图题规范） | `routers/*`、`schemas/response.py`；REST 用 FastAPI 自带 `/docs` 生成，避免手写漂移 |
| 03 环境与部署 | `.env` 全量说明（含 `REDIS_URL` 容器内形态）、端口、弱网镜像替换、常见故障表 | 本文第 3 节、`.env.dev.example` |
| 04 题目与数据规范 | 题面格式、图片命名（`图N-用途.png`）、数据文件命名、目录约定 | 第 2 节 A3 |
| 05 变更记录 + ADR | 每个结构决策一页（背景/选项/决策/影响/回滚）；版本变更记录 | 与 Git tag 对应 |
| 06 角色与看板 | 飞书多维表格：模块/负责人/状态/验收命令 | 按本方案组件拆分 |

**协作机制**：
- 每个组件提交（第 6 节）必须同步更新 05 变更记录与相关契约；接口变更先改 02 再改代码（契约先行）。
- 方案评审用飞书文档留痕，结论回写 ADR；代码评审用 PR 描述引用 ADR 链接。
- README 顶部增加「文档索引」，`docs/` 保留可离线导出的 Markdown 快照（导出脚本不涉及业务代码）。

### 4.4 影响面与验证

- 影响面：仅文档与 README，不改业务代码。
- 验证：
  1. 新成员按 00→03 从零跑通 example（记录耗时与卡点）；
  2. 前端与后端两人按 02 契约并行开发一个接口，不发生口头对齐；
  3. 文档链接巡检（每篇引用均可达），并与 `git log` 的 tag 对齐。

---

## 5. 需求四：Markdown 论文链路与 LaTeX 迁移

### 5.1 现状

| 环节 | 实现 | 问题 |
| --- | --- | --- |
| 章节骨架 | `Flows.set_flows/get_seq`（`core/flows.py:11-24,131-144`）与 `UserOutput._init_seq`（`user_output.py:31-46`），标题文案散落在 `config/md_template.toml` 与 `prompts.py` | 四处不同源；`set_flows/get_seq` 还是死代码 |
| 写作提示 | `Flows.get_write_flows`（`flows.py:61-73`）、`get_writer_prompt`（`flows.py:75-115`）拼接「背景 + 代码结果 + 模板」 | 模板里既写「标题长什么样」又写「正文怎么写」，模型自行编号，易与骨架冲突 |
| 输出格式 | `prompts.py:135-183` 用 `{format_output}`，实际是枚举 `str()` | 见 P0-8 |
| 结果拼接 | `UserOutput.get_result_to_save`（`user_output.py:134-150`）按 `seq` 用 `\n\n` 连接 | 无章节编号统一、无图题/表题、无目录、无标题层级校验 |
| 引用 | `replace_references_with_uuid`（`:67-104`）+ `sort_text_with_footnotes`（`:106-124`）+ `append_footnotes_to_text`（`:126-132`） | 只识别 `{[^n]: ...}`，与 Writer 提示词格式强耦合；编号跨节重复计数 |
| 图片引用 | Writer 被要求 `![alt](filename.png)`（`prompts.py:151-157`）；文件名来自目录 diff（`local_interpreter.py:195-210`） | 模型自由拼名 → `workflow.py:145` 的 TODO；无图题、无编号 |
| 图片 URL 改写 | `transform_link`（`common_utils.py:79-85`）只在 WS 推送时调用（`llm.py:196-202`） | 前端看到绝对 URL，`res.md` 保留相对名 —— 两边行为不一致，容易误判 |
| docx 导出 | `md_2_docx`（`common_utils.py:89-109`）：`format=markdown+tex_math_dollars`、`--mathml`、`--standalone`、`--resource-path` | 无 `--reference-doc` → 官方 Word 模板样式（页边距/字号/标题/表格）全部不生效；`--mathml` 在 Word 中兼容性需实测；失败在任务完成后抛异常（`modeling_router.py:143`） |
| Markdown 渲染 | 前端 `utils/markdown.ts:29-59` 自写 paragraph 渲染器 + KaTeX | 只处理段落内的 `$$` 与 `\(`，标题/列表里的公式与 `\[ \]` 依赖预处理（`:86-91`）；`currentTaskId` 从未写入（`:70`），图片补全逻辑实际失效 |

### 5.2 根因

1. **模板职责混淆**：`md_template.toml` 同时承担「给模型的写作指令」和「论文结构定义」，而结构本应是代码里的确定性数据。
2. **没有产物后处理层**：所有质量约束都押在 LLM 的提示词上，没有校验/兜底。
3. **图片没有注册表**：谁生成、哪一节用、描述是什么，全靠模型记。
4. **导出没有模板**：pandoc 默认样式替代了官方模板，所以「能用」但不「能交」。

### 5.3 改造方案

#### 阶段 A：确定性骨架 + 产物后处理（低风险，优先）

- A1 **单一章节来源**：新增 `backend/app/core/paper/outline.py`，定义 `SECTION_ORDER` 与每节的 `title/level/needs_images/word_budget`；`Flows`、`UserOutput.seq`、模板 key 全部从它派生（先等价迁移，不改输出）。
- A2 **res.md 后处理管线**（新增 `backend/app/core/paper/postprocess.py`）：
  1. 统一标题层级与编号（骨架写死，剥离 LLM 自带编号）；
  2. 图片：解析 `![]()` → 校验文件存在 → 缺失写 `<!-- TODO: 缺失图片 xxx -->` 并发 warning；补充图题（`图N 说明`，N 按出现顺序）；
  3. 表格：补表题（`表N 说明`）；
  4. 引用：脚注格式规范化，生成统一参考文献列表；
  5. 产出 `res.check.json`（章节齐全度、图片命中率、字数），供前端/文档展示。
- A3 **图片注册表**：`images.json`（`{section: [{file, caption, source_cell}]}`），Coder 每次执行后由 `get_created_images` 写入；Writer 提示词只允许从注册表选图（把「可用的图片链接列表」升级为「图清单 + 用途 + 建议图题」）。
- A4 **写作约束调整**：每节只输出正文（不写章节标题、不写编号）；标题、图题、表题由 A1/A2 负责。
- A5 **docx 模板**：新增 `backend/app/config/templates/thesis.docx`（官方 Word 模板另存为 reference doc），`md_2_docx` 增加 `--reference-doc`；对 `--mathml` 做 A/B（对比 `--webtex`），以 Word 中公式可编辑为准；导出失败改为发 `SystemMessage(type="error")` 而不是抛出中断。

#### 阶段 B：python 绘图与图片引用的工程化（中风险）

- B1 **绘图规范固化到 Coder 提示词**（`prompts.py:91-99`）：`dpi=300`、`bbox_inches='tight'`、语义化文件名（`<section>_<含义>.png`）、禁止同名覆盖、中文字体沿用 `local_interpreter.py:44-52` 的字体列表。
- B2 **图-节绑定**：Coder 的 `add_section`（`base_interpreter.py:63-67`）与图片注册表打通，`get_created_images(section)` 返回结果直接写入 `images.json`，不依赖全目录 diff（顺带解决 P0-1 的一半）。
- B3 **引用校验门**：postprocess 阶段若图片缺失率 > 0，任务标记 `degraded`（不失败），前端在 Writer Tab 顶部提示。
- B4 **附录/代码清单（可选）**：把 `notebook.ipynb` 的代码按节导出为附录 Markdown（竞赛论文常用），复用 `notebook_serializer` 既有结构。

#### 阶段 C：LaTeX 迁移路径（不阻塞 A/B，先「能导出」再「直接写」）

1. **C1 md → tex（最小改动，先落地）**
   - 新增 `export_to_tex(task_id)`：`pypandoc.convert_file(res.md, to="latex", extra_args=["--template=ctexart", "--resource-path=<work_dir>"])` → `res.tex`。
   - 模板：`ctexart` + `graphicx` + `booktabs` + `amsmath`，中文字体走 `xeCJK`；产物交给 TeXstudio 编译，作者原有工作流可直接衔接。
2. **C2 直接写 LaTeX（第二阶段）**
   - 启用 `FormatOutPut.LaTeX`：修掉 P0-8 后，Writer 输出「章节环境内正文」（不含 `\section`），骨架 `paper/main.tex` 负责 `\section`、`\input` 各节、`\graphicspath`。
   - 需要转义处理（`% & _ # $`）与代码块 `listings` 约定。
3. **C3 工具链与体积**
   - TeX Live 只进「导出镜像」或本地脚本，**不进默认 backend 镜像**（体积与构建时间不可接受）。
   - 备选 `tectonic`（单二进制、按需下载包），需评估首编网络依赖。
4. **C4 验收**
   - `latexmk -xelatex main.tex` 通过，页数/图表编号/参考文献正常；与 `res.docx` 内容一致率人工抽查。

### 5.4 影响面

| 模块 | 改动 | 风险 |
| --- | --- | --- |
| `core/flows.py`、`models/user_output.py`、`config/md_template.toml` | 骨架单一来源、提示词与结构解耦 | 中（影响所有论文输出，需基线对比） |
| `core/agents/writer_agent.py`、`core/prompts.py` | 输出约束、图片清单格式 | 中（提示词变更） |
| `utils/common_utils.py`、`routers/modeling_router.py` | 后处理管线、docx reference、tex 导出 | 低—中（新增函数为主） |
| 前端 | Writer Tab 展示 `res.check.json`、图题渲染 | 低 |
| 依赖 | 新增可能：`python-docx`（生成 reference 或校验）、`tectonic`（可选） | 中（需评审） |

### 5.5 验证方式

1. **基线对比**：三套 example 各跑一次，比较章节数、图片数、字数、脚注数；改造后不得出现章节缺失。
2. **图片命中率**：`res.check.json` 中「图片引用命中率 = 100%」；`res.md` 中每个 `![]()` 指向的文件真实存在。
3. **docx**：用官方 Word 模板打开 `res.docx`，检查页边距/标题样式/表格线/公式可编辑（人工验收清单）。
4. **tex**（C1）：`res.tex` 在 TeXstudio（xelatex）一次编译通过，图表编号连续。
5. **回归**：`res.json` 结构不变（前端与后续工具依赖）。

---

## 6. 需求五：Git 规范

### 6.1 现状

- 历史只有 1 个 commit：`6322755 Update README.md`（`git log`）。
- 当前分支 `trae/agent-8f9684c383e78f49`（非 `main`），`git status` 干净；远端 `origin` 指向 `YangChengyi-dev/MathModelAgent_ycydev`，默认 `main`。
- 忽略规则各自为政：`backend/.gitignore` 忽略 `.env.dev/.env.prod/project/work_dir/logs/.cursor`；`frontend/.gitignore` 忽略 `.env.development/dist/node_modules`；根 `.gitignore` 只忽略 IDE/DS_Store。
- 仓库里混入了示例数据（`backend/app/example/example/**` 的 pdf/xlsx/docx）、前端截图素材与 `assets/jupyter copy.json` 等非源码文件。
- 没有 `CONTRIBUTING`、没有提交模板、没有 tag、没有变更记录。

### 6.2 根因

单人快速迭代期的「随手提交」，在多人/多角色协作下无法定位问题、无法回滚、无法评审。

### 6.3 规范设计

#### 分支策略（trunk-based + 短分支，适配「完成一个组件即提交」）

| 分支 | 用途 | 规则 |
| --- | --- | --- |
| `main` | 唯一可交付分支 | 保护；只接受自审/评审后的合并；每个合并点可运行 |
| `feat/<area>-<short>` | 新能力 | 生命周期 ≤ 一个组件；合并后删除 |
| `fix/<area>-<short>` | 缺陷修复 | 同上；P0 缺陷可 1 天闭环 |
| `chore/<short>`、`docs/<short>` | 工程/文档 | 可批量，但仍按组件提交 |
| `v0.x.y` tag | 可交付快照 | 每个阶段结束打 tag，附 `CHANGELOG` 条目 |

`<area>` 取值：`core`（workflow/agents）、`tools`（interpreter/scholar）、`paper`（论文链路）、`image`（图像能力）、`frontend`、`deploy`、`docs`、`git`。

#### 提交粒度：什么算「一个组件」

**组件 = 可独立验证的最小改动单元**，必须满足三条：
1. 有明确的对外行为（一个函数/接口/文档页/配置项）；
2. 有一条**可执行的验证命令或可观察的产物**；
3. 不依赖同一分支里尚未提交的其他改动。

按本方案拆出的组件清单（可直接作为提交序列）：

| 组件 | 验证 |
| --- | --- |
| `fix(core): /config 移除已废弃的 DEEPSEEK 字段` | `curl /config` 200 |
| `fix(core): 写作提示词使用枚举值而非枚举对象` | 抓取一次 prompt 日志，无 `FormatOutPut.` 字面量 |
| `fix(core): AMERICAN 模板缺失时显式报错并回退 CHINA` | 提交美赛任务不崩，日志有回退说明 |
| `feat(frontend): 允许无附件提交纯文本题` | 0 文件提交跑通 |
| `feat(paper): 统一章节骨架来源` | 三套 example 章节数一致 |
| `feat(paper): res.md 图片引用校验与图题` | `res.check.json` 命中率 100% |
| `feat(deploy): 前端生产构建 + nginx 同源反代` | 设备 B 全流程 |
| `chore(deploy): compose healthcheck 与 redis 端口收敛` | `docker compose ps` healthy |
| `feat(image): PDF/docx 题面摄取` | 扫描件/文本 PDF 各一例 |
| `feat(image): 图片分类与描述清单` | `problem_images.json` 结构正确 |
| `feat(image): 视觉模型路由与降级` | 错误 key 不中断 |
| `docs: 飞书文档索引与接口契约快照` | 链接巡检 |
| `chore(git): 补充根 .gitignore 与提交模板` | `git status` 干净 |

#### 提交信息（Conventional Commits）

```
<type>(<scope>): <subject>

why: 为什么必须改（问题/证据，可引用文件:行）
how: 关键实现取舍（一句话）
verify: 执行的命令/看到的产物
refs: 关联 ADR/issue/飞书文档
```

- `type`：`feat|fix|refactor|perf|docs|test|chore|build`。
- `subject` 用中文或英文均可，但同一仓库保持一致（建议中文，与现有文档一致）。
- 禁止混合提交（格式化 + 功能 + 依赖升级放在一起）。

#### 需要的一次性动作

1. 在 `main` 上打基线 tag：`v0.1.0-baseline`（当前 commit 即可）。
2. 补 `CONTRIBUTING.md`（分支/提交/验收模板）与 `CHANGELOG.md`（与 tag 对齐）。
3. 统一 `.cursor/` 策略：当前 `backend/.gitignore` 忽略了 `.cursor/`，但根目录 `.cursor/rules/*` 实际**已被跟踪** —— 二选一（跟踪则删除该忽略项并纳入评审；忽略则把规则迁到 `docs/`），避免规则与代码继续漂移。
4. 根 `.gitignore` 补齐（低风险）：`node_modules/`、`.venv/`、`__pycache__/`、`*.log`、`logs/`、`.env`、`.env.*`，并用 `!.env.example`、`!.env.dev.example` 白名单保留模板。
5. **高风险，需用户确认**：示例数据/图片素材是否迁 Git LFS 或移出仓库；是否清理死代码与大文件（会改变历史与产物路径）。

### 6.4 影响面与验证

- 影响面：仓库流程与文档，不改业务逻辑（`.gitignore` 调整属配置类低风险）。
- 验证：
  1. `git log --oneline --graph` 中每个 commit 都能对应一个组件与一条验证记录；
  2. 任一 P0 缺陷可用 `git bisect` 定位（需要 ≥ 3 个粒度正确的提交）；
  3. `git status` 在跑过一次完整任务后仍干净（产物已被忽略）；
  4. 打 tag 后可从 tag 检出并跑通 example。

---

## 7. 总体路线图（阶段、前置依赖、可并行项）

| 阶段 | 目标 | 关键内容 | 前置依赖 | 可并行 | 主要风险 | 出口验收 |
| --- | --- | --- | --- | --- | --- | --- |
| **P0 基线冻结与止血** | 现状可复现、P0 缺陷清零 | 三套 example 跑基线并归档产物；修 P0-3/6/7/8；补 `res.check` 雏形；`v0.1.0-baseline` tag | 无 | 与「文档体系」「Git 规范」并行 | 低（改动小、可逐条回滚） | example 全流程跑通；`/config` 200；docker 单机起得来 |
| **P1 协作基座** | 知识可引用、提交可追溯 | 飞书 7 篇文档骨架；CONTRIBUTING/CHANGELOG/提交模板；`.gitignore` 收敛 | P0（术语与现状定稿） | 与 P0 部分并行 | 低（零业务代码） | 新人按文档跑通；提交粒度检查通过 |
| **P2 跨设备可用** | 局域网任意设备可用 | 前端生产构建 + nginx 同源反代；相对 URL；compose healthcheck/restart/端口收敛；静态路径去 CWD 依赖 | P0 | 与 P3 并行 | 中（反代与 WS 升级、图片 URL 语义变更） | 设备 B + 手机全流程；`res.docx` 可下载 |
| **P3 论文链路确定性** | 产物可交付 | 骨架单一来源；res.md 后处理（图题/编号/校验）；图片注册表；docx `--reference-doc` | P0 | 与 P2 并行 | 中（影响全部输出，需基线对比） | 图片命中率 100%；docx 套用官方模板 |
| **P4 图像阶段 A（无视觉）** | 带图题不崩、纯文字题解禁 | 无附件提交；PDF/docx 题面摄取；`problem_images.json` + 人工描述；`IMAGE_MODE=off/describe` | P2（上传链路）或 P0（仅无附件） | 与 P3 并行 | 中（提示词与输入契约变化） | 扫描件题降级可见；文本题不受影响 |
| **P5 图像阶段 B/C（视觉/tikz）** | 图像题质量提升 | 视觉模型槽位；分类+描述；三态路由与降级；tikz 可选工具 | P4 | 与 P6 并行 | 中高（多厂商多模态差异、镜像体积） | 视觉开关三态验证；tikz 缺失不影响主链路 |
| **P6 LaTeX 导出** | 论文可进 TeXstudio | `md → tex`（ctexart）先行；`FormatOutPut.LaTeX` 打通；导出镜像/脚本 | P3 | 与 P5 并行 | 中（字体/模板/编译环境） | `res.tex` 一次编译通过 |
| **P7 可观测性收尾** | 成本与失败可解释 | 接线 `DataRecorder`（token/耗时/成本落 json）；任务状态与失败原因；`/track` 实现；日志与消息文件打通 | P0 | 全程可插 | 低—中（litellm callback 稳定性） | 每个任务有成本与阶段耗时报表 |

**依赖关系摘要**

```
P0 ──┬─> P1（文档/流程）
     ├─> P2（部署）─┐
     ├─> P3（论文）─┤
     ├─> P4（图像A）─> P5（视觉/tikz）
     └─> P7（可观测性）
P3 ──> P6（LaTeX）
```

**排序理由**：先止血与可复现（P0），再让协作与交付通道成立（P1/P2），然后才是质量与能力扩展（P3/P4/P5/P6）。图像能力放在论文链路之后，是因为论文侧的「图片注册表 + 引用校验」正是图像题产出的落点，先做可避免两套机制。

---

## 8. 回归验证基线（现状可用的命令）

```bash
# 1) 后端单元测试（现有）
cd backend && python -m unittest discover -s app/tests -p 'test_*.py'

# 2) 启动后端（本地）
cd backend && ENV=DEV uvicorn app.main:app --host 0.0.0.0 --port 8000

# 3) 无前端跑一次样例（示例题 3 = 2024高教杯C题）
curl -X POST http://localhost:8000/example \
  -H 'Content-Type: application/json' \
  -d '{"example_id":"3","source":"2024高教杯C题"}'

# 4) 观察该任务的完整消息流水（现成的审计原料）
tail -f backend/logs/messages/<task_id>.json

# 5) 产物检查
ls -l backend/project/work_dir/<task_id>/     # notebook.ipynb / res.json / res.md / res.docx / *.png

# 6) 前端类型门（改动前端时必跑）
cd frontend && pnpm build
```

**判定标准（每次组件提交都适用）**
1. `res.md` 章节数 == 骨架定义数，且每节非空；
2. `res.md` 中每个 `![]()` 指向的文件存在（改造后由 `res.check.json` 断言）；
3. `res.docx` 能打开，公式可编辑，表格有框线；
4. WS 最终收到 `type="success"` 的系统消息；
5. 无新增 traceback（`backend/logs/<date>_error.log`）。

**测试设施待补（需评审后执行）**
- `pytest` 未在 dev 组（`pyproject.toml:41-44` 只有 `ruff`），当前只能用 `unittest`；
- `tests/test_e2b.py:6-14` 对 `dotenv` 做了 try/except，但无 E2B key 时应走 `skipTest`，建议补显式跳过条件；
- 缺少流程级测试（workflow/flows/user_output），建议先用「example 金样本对比」脚本替代。

---

## 9. 边界与需用户确认的高风险项

**明确不做（与仓库边界一致）**
- 模型训练/微调、模型服务本体；
- 账号与权限后台（登录页仅为占位，若需公网必须先补最小鉴权，属新需求）；
- CI/CD 平台建设（仓库无 `.github/`，评审用飞书文档与 PR 描述承载）；
- benchmark 体系、LaTeX 模板工程本体、E2B/云沙盒厂商实现。

**高风险，需先确认再动**
1. 删除冗余依赖（`celery/semanticscholar/aiofile/httpx/websocket`）与死代码（`DataRecorder` 若接线则保留）；
2. 升级 `litellm`/`pydantic`/计算栈（会改变模型调用行为与 `uv.lock`）；
3. 修改 `.env.*` 默认值或把 compose 的 `env_file` 改为可选（影响现有用户）；
4. 示例数据/素材迁 Git LFS 或移出仓库（改写历史与路径）；
5. 公网暴露、域名、TLS；
6. 引入 TeX 工具链或 OCR/视觉依赖（镜像体积与许可证）。

**需要沉淀为团队约定的技术结论**
1. 章节骨架只允许有一个定义源（`core/paper/outline.py`），其余全部派生。
2. 论文产物必须可被机器校验：`res.check.json` 是交付物的一部分。
3. 图片一律「先注册后引用」，禁止自由拼文件名。
4. 所有对外地址（API/WS/静态资源）在部署形态下必须是**相对路径**，绝对地址只能由配置显式注入。
5. 模型选择按「能力标签（text/vision）+ 角色」路由，禁止把视觉能力硬编码进某个 Agent。
6. `main` 永远可运行；一个组件一个提交，提交信息必须包含验证方式。

---

## 附录 A：关键文件索引（按本文引用顺序）

| 文件 | 关键行 | 用途 |
| --- | --- | --- |
| `backend/app/main.py` | 18-19, 39-46, 48-52 | 应用启动、CORS、静态挂载 |
| `backend/app/routers/modeling_router.py` | 23-53, 56-105, 108-143 | 任务入口、落盘、后台执行、docx 导出 |
| `backend/app/core/workflow.py` | 32-49, 65-67, 76-83, 98-113, 118-157, 161-181 | 主流程编排 |
| `backend/app/core/flows.py` | 11-24, 26-59, 61-73, 75-115, 131-144 | 章节与提示词拼装 |
| `backend/app/core/prompts.py` | 4-26, 31-57, 60-132, 135-183 | 四类提示词 |
| `backend/app/core/agents/coder_agent.py` | 39-203 | 代码生成/执行/反思 |
| `backend/app/core/agents/writer_agent.py` | 38-141 | 分节写作与文献工具 |
| `backend/app/core/llm/llm.py` | 37-90, 92-186, 188-215 | 模型调用、工具调用修复、消息推送 |
| `backend/app/core/llm/llm_factory.py` | 11-40 | 四个模型槽位 |
| `backend/app/config/setting.py` | 18-56, 58-69 | 配置项 |
| `backend/app/models/user_output.py` | 31-46, 67-132, 134-160 | 章节顺序、引用编号、res.md 落盘 |
| `backend/app/utils/common_utils.py` | 21-41, 45-48, 60-85, 89-120 | 目录、模板、文件、图片链接、docx、脚注 |
| `backend/app/tools/local_interpreter.py` | 26-54, 56-131, 133-193, 195-210 | 本地 kernel、输出解析、图片识别 |
| `backend/app/tools/base_interpreter.py` | 63-76 | 分段输出（未接线） |
| `backend/app/tools/interpreter_factory.py` | 10-42 | 解释器选择 |
| `backend/app/config/md_template.toml` | 1-158 | 论文写作提示模板 |
| `frontend/src/components/UserStepper.vue` | 89-121, 157, 184-190 | 提交入口与附件白名单 |
| `frontend/src/apis/submitModelingApi.ts` | 12-37 | 提交表单（写死 CHINA） |
| `frontend/src/stores/task.ts` | 15-26, 53-71 | WS 订阅与消息过滤 |
| `frontend/src/utils/markdown.ts` | 29-59, 66-78, 86-91 | Markdown/KaTeX 渲染 |
| `frontend/src/components/AgentEditor/WriterEditor.vue` | 34-47, 50-61 | 论文展示与排序 |
| `docker-compose.yml` | 4-31, 33-48, 50-52 | 三服务编排 |
| `backend/Dockerfile` / `frontend/Dockerfile` | 1-25 / 1-15 | 镜像构建 |
| `backend/.env.dev.example` | 27-44 | 后端配置模板 |
| `frontend/.env.example` | 1-2 | 前端地址配置 |
| `backend/pyproject.toml` | 7-44 | 依赖与工具配置 |
| `.cursor/rules/ws-frontend-backend-interaction.mdc` | 8, 38-44 | 已漂移的接口说明 |
