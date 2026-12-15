# 变更记录

格式参考 Keep a Changelog；版本号与提交哈希对应仓库本地提交。

## [Unreleased]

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
- 新增可选环境变量 `DOCX_REFERENCE_DOC`（默认空 = 原导出行为）、`VISION_MODEL`（默认空 = 未配置视觉模型），无需迁移。
- `/modeling` 返回体新增 `attachments` / `warnings` / `vision_configured` 三个字段，旧前端忽略即可。

### 已知问题

- `app/tests/test_common_utils.py::test_split_footnotes` 为改造前既有失败（`split_footnotes` 不清理正文中的内联 `[^1]` 标记），未在本次范围内修复。
- CoderAgent 超限分支返回字符串而非 `CoderToWriter`，调用方取 `.code_response` 会异常（见 `docs/architecture.md` 第 8 节）。
- 美赛（`AMERICAN`）模板尚未实现，服务端回退 `CHINA`。
- 视觉模型未接入：图片只能通过启发式分类与用户文字说明参与建模/写作；pdf/docx 中的内嵌图片暂不提取。
